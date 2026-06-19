import shutil
import sqlite3
import hashlib
import aiofiles
from datetime import datetime
from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pathlib import Path

app = FastAPI(title="CloudDisk Chunk Upload Service")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

BASE_DIR = Path(__file__).parent
CHUNK_DIR = BASE_DIR / "temp_chunks"
UPLOAD_DIR = BASE_DIR / "uploads"
DB_PATH = BASE_DIR / "cloudisk.db"
CHUNK_DIR.mkdir(exist_ok=True)
UPLOAD_DIR.mkdir(exist_ok=True)

CHUNK_SIZE = 2 * 1024 * 1024
DEMO_USER_ID = "demo_user_001"


def init_db():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS file_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            md5 TEXT UNIQUE NOT NULL,
            file_size INTEGER NOT NULL,
            storage_path TEXT NOT NULL,
            original_name TEXT,
            ref_count INTEGER DEFAULT 1,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS user_files (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL,
            file_md5 TEXT NOT NULL,
            display_name TEXT NOT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, file_md5)
        )
        """
    )
    conn.commit()
    conn.close()


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def build_upload_key(filename: str, file_size: int) -> str:
    raw = f"{filename}__{file_size}"
    return hashlib.md5(raw.encode("utf-8")).hexdigest()


def get_chunk_dir(filename: str, file_size: int) -> Path:
    return CHUNK_DIR / build_upload_key(filename, file_size)


def merged_file_path(md5: str, filename: str) -> Path:
    suffix = Path(filename).suffix
    return UPLOAD_DIR / f"{md5}{suffix}"


def compute_file_md5(filepath: Path) -> str:
    h = hashlib.md5()
    with open(filepath, "rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


init_db()


@app.get("/api/health")
async def health_check():
    return {"status": "ok"}


@app.post("/api/upload/chunk")
async def upload_chunk(
    filename: str = Form(...),
    file_size: int = Form(...),
    chunk_index: int = Form(...),
    total_chunks: int = Form(...),
    file: UploadFile = File(...),
):
    file_dir = get_chunk_dir(filename, file_size)
    file_dir.mkdir(parents=True, exist_ok=True)

    chunk_path = file_dir / f"chunk_{chunk_index}"

    async with aiofiles.open(chunk_path, "wb") as out_file:
        while content := await file.read(1024 * 1024):
            await out_file.write(content)

    return {
        "status": "success",
        "upload_key": build_upload_key(filename, file_size),
        "chunk_index": chunk_index,
        "total_chunks": total_chunks,
    }


@app.get("/api/upload/status")
async def get_upload_status(filename: str = Query(...), file_size: int = Query(...)):
    upload_key = build_upload_key(filename, file_size)
    file_dir = get_chunk_dir(filename, file_size)

    if not file_dir.exists():
        return {
            "filename": filename,
            "file_size": file_size,
            "upload_key": upload_key,
            "uploaded_chunks": [],
            "merged": False,
        }

    uploaded = []
    for entry in file_dir.iterdir():
        if entry.is_file() and entry.name.startswith("chunk_"):
            try:
                idx = int(entry.name.split("_")[1])
                uploaded.append(idx)
            except (ValueError, IndexError):
                pass

    uploaded.sort()

    return {
        "filename": filename,
        "file_size": file_size,
        "upload_key": upload_key,
        "uploaded_chunks": uploaded,
        "merged": any(UPLOAD_DIR.glob(f"*{upload_key}*")),
    }


@app.post("/api/upload/quick")
async def quick_upload(
    md5: str = Form(...),
    file_size: int = Form(...),
    filename: str = Form(...),
    user_id: str = Form(DEMO_USER_ID),
):
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute("SELECT * FROM file_records WHERE md5 = ?", (md5,))
        row = cur.fetchone()

        if not row:
            return {
                "status": "not_found",
                "md5": md5,
                "message": "No matching file found, need normal upload",
            }

        if row["file_size"] != file_size:
            raise HTTPException(
                status_code=400,
                detail=f"MD5 collision? md5={md5} size mismatch: {row['file_size']} vs {file_size}",
            )

        try:
            cur.execute(
                "INSERT OR IGNORE INTO user_files (user_id, file_md5, display_name) VALUES (?, ?, ?)",
                (user_id, md5, filename),
            )
            inserted = cur.rowcount > 0
            if inserted:
                cur.execute(
                    "UPDATE file_records SET ref_count = ref_count + 1 WHERE md5 = ?",
                    (md5,),
                )
            conn.commit()
        except sqlite3.IntegrityError:
            inserted = False
            pass

        return {
            "status": "success",
            "quick_upload": True,
            "md5": md5,
            "display_name": filename,
            "saved_path": row["storage_path"],
            "ref_count": row["ref_count"] + (1 if inserted else 0),
        }
    finally:
        conn.close()


@app.post("/api/upload/merge")
async def merge_chunks(
    filename: str = Form(...),
    file_size: int = Form(...),
    total_chunks: int = Form(...),
    user_id: str = Form(DEMO_USER_ID),
):
    file_dir = get_chunk_dir(filename, file_size)
    if not file_dir.exists():
        raise HTTPException(status_code=404, detail="No chunks found for this file")

    missing = []
    for i in range(total_chunks):
        if not (file_dir / f"chunk_{i}").exists():
            missing.append(i)

    if missing:
        raise HTTPException(
            status_code=400,
            detail=f"Missing chunks: {missing}",
        )

    temp_output = file_dir / f".merged_{filename}"

    async with aiofiles.open(temp_output, "wb") as out_file:
        for i in range(total_chunks):
            chunk_path = file_dir / f"chunk_{i}"
            async with aiofiles.open(chunk_path, "rb") as chunk_file:
                while content := await chunk_file.read(1024 * 1024):
                    await out_file.write(content)

    file_md5 = compute_file_md5(temp_output)
    final_path = merged_file_path(file_md5, filename)

    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute("SELECT * FROM file_records WHERE md5 = ?", (file_md5,))
        existing = cur.fetchone()

        if existing:
            temp_output.unlink(missing_ok=True)
            inserted = False
            try:
                cur.execute(
                    "INSERT OR IGNORE INTO user_files (user_id, file_md5, display_name) VALUES (?, ?, ?)",
                    (user_id, file_md5, filename),
                )
                inserted = cur.rowcount > 0
                if inserted:
                    cur.execute(
                        "UPDATE file_records SET ref_count = ref_count + 1 WHERE md5 = ?",
                        (file_md5,),
                    )
                conn.commit()
            except sqlite3.IntegrityError:
                inserted = False
                pass

            try:
                shutil.rmtree(file_dir)
            except Exception:
                pass

            return {
                "status": "success",
                "quick_upload": False,
                "deduplicated": True,
                "md5": file_md5,
                "filename": filename,
                "saved_path": existing["storage_path"],
                "ref_count": existing["ref_count"] + (1 if inserted else 0),
                "message": "File already exists, reference added (backend-side deduplication)",
            }

        temp_output.rename(final_path)

        cur.execute(
            "INSERT INTO file_records (md5, file_size, storage_path, original_name) VALUES (?, ?, ?, ?)",
            (file_md5, file_size, str(final_path), filename),
        )
        cur.execute(
            "INSERT OR IGNORE INTO user_files (user_id, file_md5, display_name) VALUES (?, ?, ?)",
            (user_id, file_md5, filename),
        )
        conn.commit()

        try:
            shutil.rmtree(file_dir)
        except Exception:
            pass

        return {
            "status": "success",
            "quick_upload": False,
            "deduplicated": False,
            "md5": file_md5,
            "filename": filename,
            "saved_path": str(final_path),
            "ref_count": 1,
        }
    finally:
        conn.close()


@app.get("/api/user/files")
async def list_user_files(user_id: str = Query(DEMO_USER_ID)):
    conn = get_db()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT uf.display_name, uf.created_at,
                   fr.md5, fr.file_size, fr.storage_path, fr.ref_count
            FROM user_files uf
            JOIN file_records fr ON uf.file_md5 = fr.md5
            WHERE uf.user_id = ?
            ORDER BY uf.created_at DESC
            """,
            (user_id,),
        )
        rows = cur.fetchall()
        return {
            "user_id": user_id,
            "files": [dict(r) for r in rows],
        }
    finally:
        conn.close()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000)
