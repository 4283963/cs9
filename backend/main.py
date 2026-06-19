import os
import shutil
import aiofiles
from typing import Optional
from fastapi import FastAPI, UploadFile, File, Form, HTTPException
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


@app.get("/api/health")
async def health_check():
    return {"status": "ok"}


@app.post("/api/upload/chunk")
async def upload_chunk(
    file_id: str = Form(...),
    chunk_index: int = Form(...),
    total_chunks: int = Form(...),
    filename: str = Form(...),
    file: UploadFile = File(...),
):
    file_dir = CHUNK_DIR / file_id
    file_dir.mkdir(parents=True, exist_ok=True)

    chunk_filename = f"chunk_{chunk_index}"
    chunk_path = file_dir / chunk_filename

    async with aiofiles.open(chunk_path, "wb") as out_file:
        while content := await file.read(1024 * 1024):
            await out_file.write(content)

    return {
        "status": "success",
        "file_id": file_id,
        "chunk_index": chunk_index,
        "total_chunks": total_chunks,
    }


@app.get("/api/upload/status/{file_id}")
async def get_upload_status(file_id: str):
    file_dir = CHUNK_DIR / file_id
    if not file_dir.exists():
        return {"file_id": file_id, "uploaded_chunks": [], "merged": False}

    uploaded = []
    for entry in file_dir.iterdir():
        if entry.is_file() and entry.name.startswith("chunk_"):
            try:
                idx = int(entry.name.split("_")[1])
                uploaded.append(idx)
            except (ValueError, IndexError):
                pass

    uploaded.sort()
    merged_file = UPLOAD_DIR / f"{file_id}"
    merged = merged_file.exists()

    return {
        "file_id": file_id,
        "uploaded_chunks": uploaded,
        "merged": merged,
    }


@app.post("/api/upload/merge")
async def merge_chunks(
    file_id: str = Form(...),
    filename: str = Form(...),
    total_chunks: int = Form(...),
):
    file_dir = CHUNK_DIR / file_id
    if not file_dir.exists():
        raise HTTPException(status_code=404, detail="No chunks found for this file_id")

    missing = []
    for i in range(total_chunks):
        chunk_path = file_dir / f"chunk_{i}"
        if not chunk_path.exists():
            missing.append(i)

    if missing:
        raise HTTPException(
            status_code=400,
            detail=f"Missing chunks: {missing}",
        )

    suffix = Path(filename).suffix
    output_path = UPLOAD_DIR / f"{file_id}{suffix}"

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
        "file_id": file_id,
        "filename": filename,
        "saved_path": str(output_path),
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000)
