import os
import threading
import requests

BASE_URL = "http://localhost:8000"
CHUNK_SIZE = 2 * 1024 * 1024


def ensure_file(path, size_mb):
    target = size_mb * 1024 * 1024
    if not os.path.exists(path) or os.path.getsize(path) != target:
        with open(path, "wb") as f:
            f.write(os.urandom(target))
    return path


def upload_and_merge(path, log_prefix=""):
    file_size = os.path.getsize(path)
    filename = os.path.basename(path)
    total_chunks = (file_size + CHUNK_SIZE - 1) // CHUNK_SIZE

    print(f"{log_prefix}[{filename}] size={file_size} chunks={total_chunks}")

    status = requests.get(
        f"{BASE_URL}/api/upload/status",
        params={"filename": filename, "file_size": file_size},
    ).json()
    uploaded = set(status.get("uploaded_chunks", []))
    print(f"{log_prefix}[{filename}] resume -> already {sorted(uploaded)}")

    with open(path, "rb") as f:
        for i in range(total_chunks):
            if i in uploaded:
                continue
            data = f.read(CHUNK_SIZE)
            files = {"file": (f"chunk_{i}", data, "application/octet-stream")}
            form = {
                "filename": filename,
                "file_size": str(file_size),
                "chunk_index": str(i),
                "total_chunks": str(total_chunks),
            }
            r = requests.post(f"{BASE_URL}/api/upload/chunk", data=form, files=files)
            assert r.status_code == 200, f"{log_prefix}chunk {i} failed: {r.text}"

    r = requests.post(
        f"{BASE_URL}/api/upload/merge",
        data={
            "filename": filename,
            "file_size": str(file_size),
            "total_chunks": str(total_chunks),
        },
    )
    assert r.status_code == 200, f"{log_prefix}merge failed: {r.text}"
    saved_path = r.json()["saved_path"]
    print(f"{log_prefix}[{filename}] merged -> {saved_path}")

    with open(path, "rb") as a, open(saved_path, "rb") as b:
        assert a.read() == b.read(), f"{log_prefix}content mismatch!"
    print(f"{log_prefix}[{filename}] content verified ✓")
    return saved_path


def test_health():
    r = requests.get(f"{BASE_URL}/api/health")
    print(f"Health check: {r.status_code} - {r.json()}")
    assert r.status_code == 200


def test_single_upload():
    path = ensure_file("/tmp/testfile.bin", 5)
    upload_and_merge(path, log_prefix="single ")


def test_concurrent_isolation():
    """两个不同文件并发上传，验证临时目录相互隔离、合并内容不串片。"""
    file_a = ensure_file("/tmp/iso_alpha.bin", 5)
    file_b = ensure_file("/tmp/iso_beta.bin", 7)

    results = {}
    errors = {}

    def worker(tag, path):
        try:
            results[tag] = upload_and_merge(path, log_prefix=f"[{tag}] ")
        except Exception as e:
            errors[tag] = e

    t1 = threading.Thread(target=worker, args=("A", file_a))
    t2 = threading.Thread(target=worker, args=("B", file_b))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    assert not errors, f"concurrent upload errors: {errors}"

    with open(file_a, "rb") as a, open(results["A"], "rb") as aa:
        assert a.read() == aa.read(), "A content corrupted (mixing happened!)"
    with open(file_b, "rb") as b, open(results["B"], "rb") as bb:
        assert b.read() == bb.read(), "B content corrupted (mixing happened!)"

    print("\n✓ Concurrent isolation verified: both files merged correctly, no mixing")


if __name__ == "__main__":
    test_health()
    test_single_upload()
    test_concurrent_isolation()
    print("\n=== ALL TESTS PASSED ===")
