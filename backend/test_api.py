import os
import requests

BASE_URL = "http://localhost:8000"

def test_health():
    r = requests.get(f"{BASE_URL}/api/health")
    print(f"Health check: {r.status_code} - {r.json()}")
    assert r.status_code == 200

def test_full_upload():
    test_file = "/tmp/testfile.bin"
    if not os.path.exists(test_file):
        print("Creating test file...")
        with open(test_file, "wb") as f:
            f.write(os.urandom(5 * 1024 * 1024))

    file_id = "test_python_" + str(os.getpid())
    chunk_size = 2 * 1024 * 1024
    file_size = os.path.getsize(test_file)
    total_chunks = (file_size + chunk_size - 1) // chunk_size
    filename = os.path.basename(test_file)

    print(f"File: {filename}, size: {file_size}, total chunks: {total_chunks}, file_id: {file_id}")

    with open(test_file, "rb") as f:
        for i in range(total_chunks):
            data = f.read(chunk_size)
            files = {"file": (f"chunk_{i}", data, "application/octet-stream")}
            form = {
                "file_id": file_id,
                "chunk_index": str(i),
                "total_chunks": str(total_chunks),
                "filename": filename,
            }
            r = requests.post(f"{BASE_URL}/api/upload/chunk", data=form, files=files)
            print(f"  Upload chunk {i}: {r.status_code} - {r.json()}")
            assert r.status_code == 200

    status = requests.get(f"{BASE_URL}/api/upload/status/{file_id}").json()
    print(f"Status: {status}")

    merge_form = {
        "file_id": file_id,
        "filename": filename,
        "total_chunks": str(total_chunks),
    }
    r = requests.post(f"{BASE_URL}/api/upload/merge", data=merge_form)
    print(f"Merge: {r.status_code} - {r.json()}")
    assert r.status_code == 200

    saved_path = r.json()["saved_path"]
    assert os.path.exists(saved_path), f"Merged file not found: {saved_path}"
    with open(test_file, "rb") as a, open(saved_path, "rb") as b:
        assert a.read() == b.read(), "Content mismatch!"
    print("✓ Content verified, files match!")

if __name__ == "__main__":
    test_health()
    test_full_upload()
    print("\n=== ALL TESTS PASSED ===")
