import shutil
import hashlib
import aiofiles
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
CHUNK_DIR.mkdir(exist_ok=True)
UPLOAD_DIR.mkdir(exist_ok=True)

CHUNK_SIZE = 2 * 1024 * 1024


def build_upload_key(filename: str, file_size: int) -> str:
    raw = f"{filename}__{file_size}"
    return hashlib.md5(raw.encode("utf-8")).hexdigest()


def get_chunk_dir(filename: str, file_size: int) -> Path:
    return CHUNK_DIR / build_upload_key(filename, file_size)


def merged_file_path(filename: str, file_size: int) -> Path:
    suffix = Path(filename).suffix
    return UPLOAD_DIR / f"{build_upload_key(filename, file_size)}{suffix}"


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
        "merged": merged_file_path(filename, file_size).exists(),
    }


@app.post("/api/upload/merge")
async def merge_chunks(
    filename: str = Form(...),
    file_size: int = Form(...),
    total_chunks: int = Form(...),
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

    output_path = merged_file_path(filename, file_size)

    async with aiofiles.open(output_path, "wb") as out_file:
        for i in range(total_chunks):
            chunk_path = file_dir / f"chunk_{i}"
            async with aiofiles.open(chunk_path, "rb") as chunk_file:
                while content := await chunk_file.read(1024 * 1024):
                    await out_file.write(content)

    try:
        shutil.rmtree(file_dir)
    except Exception:
        pass

    return {
        "status": "success",
        "filename": filename,
        "upload_key": build_upload_key(filename, file_size),
        "saved_path": str(output_path),
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000)
