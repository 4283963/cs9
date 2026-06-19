import os
import requests

BASE = "http://localhost:8000"
CHUNK = 2 * 1024 * 1024

path = "/tmp/resume_test.bin"
with open(path, "wb") as f:
    f.write(os.urandom(5 * 1024 * 1024))

size = os.path.getsize(path)
name = os.path.basename(path)
total = (size + CHUNK - 1) // CHUNK
print(f"file={name} size={size} total={total}")

with open(path, "rb") as f:
    for i in range(2):
        data = f.read(CHUNK)
        r = requests.post(
            f"{BASE}/api/upload/chunk",
            data={
                "filename": name,
                "file_size": str(size),
                "chunk_index": str(i),
                "total_chunks": str(total),
            },
            files={"file": (f"chunk_{i}", data)},
        )
        print(f"  upload chunk {i}: {r.status_code}")

st = requests.get(
    f"{BASE}/api/upload/status", params={"filename": name, "file_size": size}
).json()
print(f"  status -> uploaded_chunks={st['uploaded_chunks']} upload_key={st['upload_key']}")
assert st["uploaded_chunks"] == [0, 1], "resume status wrong"

with open(path, "rb") as f:
    for i in range(total):
        data = f.read(CHUNK)
        r = requests.post(
            f"{BASE}/api/upload/chunk",
            data={
                "filename": name,
                "file_size": str(size),
                "chunk_index": str(i),
                "total_chunks": str(total),
            },
            files={"file": (f"chunk_{i}", data)},
        )
        assert r.status_code == 200

r = requests.post(
    f"{BASE}/api/upload/merge",
    data={"filename": name, "file_size": str(size), "total_chunks": str(total)},
)
saved = r.json()["saved_path"]
print(f"  merged -> {saved}")
with open(path, "rb") as a, open(saved, "rb") as b:
    assert a.read() == b.read()
print("OK: resume verified - same filename+size hits same dir, chunks preserved")
