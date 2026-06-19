import os
import shutil
import hashlib
import requests
from pathlib import Path

BASE_URL = "http://localhost:8000"
CHUNK_SIZE = 2 * 1024 * 1024
UPLOAD_DIR = Path(__file__).parent / "uploads"
DB_PATH = Path(__file__).parent / "cloudisk.db"


import sqlite3
import sys
sys.path.insert(0, str(Path(__file__).parent))
from main import init_db


def reset_env():
    if UPLOAD_DIR.exists():
        shutil.rmtree(UPLOAD_DIR)
    UPLOAD_DIR.mkdir()
    init_db()
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("DELETE FROM user_files")
    cur.execute("DELETE FROM file_records")
    conn.commit()
    conn.close()


def ensure_file(path, size_mb):
    target = size_mb * 1024 * 1024
    with open(path, "wb") as f:
        f.write(os.urandom(target))
    return path


def compute_md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def upload_full(path, user_id="demo_user_001"):
    file_size = os.path.getsize(path)
    filename = os.path.basename(path)
    total = (file_size + CHUNK_SIZE - 1) // CHUNK_SIZE

    with open(path, "rb") as f:
        for i in range(total):
            data = f.read(CHUNK_SIZE)
            r = requests.post(
                f"{BASE_URL}/api/upload/chunk",
                data={
                    "filename": filename,
                    "file_size": str(file_size),
                    "chunk_index": str(i),
                    "total_chunks": str(total),
                },
                files={"file": (f"chunk_{i}", data)},
            )
            assert r.status_code == 200

    r = requests.post(
        f"{BASE_URL}/api/upload/merge",
        data={
            "filename": filename,
            "file_size": str(file_size),
            "total_chunks": str(total),
            "user_id": user_id,
        },
    )
    assert r.status_code == 200
    return r.json()


def try_quick(path, user_id="demo_user_001"):
    md5 = compute_md5(path)
    r = requests.post(
        f"{BASE_URL}/api/upload/quick",
        data={
            "md5": md5,
            "file_size": str(os.path.getsize(path)),
            "filename": os.path.basename(path),
            "user_id": user_id,
        },
    )
    return r.json()


def test_quick_upload_flow():
    """秒传完整流程：先正常传 A → 再传同内容的 B → B 秒传成功"""
    reset_env()

    file_a = "/tmp/quick_test_A.bin"
    file_b = "/tmp/quick_test_B_copy_of_A.bin"
    ensure_file(file_a, 5)
    shutil.copy(file_a, file_b)

    md5_a = compute_md5(file_a)
    md5_b = compute_md5(file_b)
    assert md5_a == md5_b, "Sanity check: copies should have same MD5"
    print(f"[1] File MD5 = {md5_a}, size={os.path.getsize(file_a)}")

    print("[2] Quick check before upload -> should be not_found")
    q = try_quick(file_a)
    assert q["status"] == "not_found", f"Expected not_found, got {q}"
    print(f"    -> {q}")

    print("[3] Normal upload file A...")
    merge = upload_full(file_a)
    assert merge["md5"] == md5_a
    assert merge["ref_count"] == 1
    assert merge["deduplicated"] is False
    print(f"    -> ref_count={merge['ref_count']}, saved={merge['saved_path']}")

    print("[4] Quick check after upload -> should succeed")
    q = try_quick(file_a)
    assert q["status"] == "success", f"Expected success, got {q}"
    assert q["quick_upload"] is True
    print(f"    -> CAN QUICK UPLOAD, ref_count={q['ref_count']}")

    print("[5] Upload file B (same content, different name, DIFFERENT USER) via quick...")
    qb = try_quick(file_b, user_id="demo_user_002")
    assert qb["status"] == "success"
    assert qb["quick_upload"] is True
    assert qb["display_name"] == "quick_test_B_copy_of_A.bin"
    assert qb["ref_count"] == 2
    print(f"    -> QUICK UPLOAD SUCCESS by user_002, display_name={qb['display_name']}, ref_count={qb['ref_count']}")

    print("[6] Verify user_files: user_001 has A, user_002 has B")
    list_1 = requests.get(f"{BASE_URL}/api/user/files", params={"user_id": "demo_user_001"}).json()
    list_2 = requests.get(f"{BASE_URL}/api/user/files", params={"user_id": "demo_user_002"}).json()
    names_1 = [f["display_name"] for f in list_1["files"]]
    names_2 = [f["display_name"] for f in list_2["files"]]
    assert "quick_test_A.bin" in names_1, f"user1 missing A: {names_1}"
    assert "quick_test_B_copy_of_A.bin" in names_2, f"user2 missing B: {names_2}"
    for f in list_1["files"] + list_2["files"]:
        assert f["md5"] == md5_a
    assert list_1["files"][0]["ref_count"] == 2
    print(f"    -> file_records.ref_count = {list_1['files'][0]['ref_count']}")

    print("\n✅ QUICK UPLOAD TEST PASSED: same MD5 -> instant upload, 0 bytes transferred")


def test_backend_dedupe_on_merge():
    """用户绕过秒传直接分片上传相同文件，merge 时也会被去重"""
    reset_env()

    file_a = "/tmp/dedupe_a.bin"
    file_b = "/tmp/dedupe_b.bin"
    ensure_file(file_a, 5)
    shutil.copy(file_a, file_b)

    print("[1] Upload file A normally...")
    r1 = upload_full(file_a)
    assert r1["deduplicated"] is False
    assert r1["ref_count"] == 1
    print(f"    -> ref={r1['ref_count']}")

    print("[2] Upload file B (same content, DIFFERENT USER) normally, no quick check...")
    r2 = upload_full(file_b, user_id="demo_user_002")
    assert r2["deduplicated"] is True
    assert r2["ref_count"] == 2
    print(f"    -> backend deduplicated! ref={r2['ref_count']}, message={r2['message']}")

    print("\n✅ BACKEND DEDUP TEST PASSED: merge-time detection")


if __name__ == "__main__":
    test_quick_upload_flow()
    test_backend_dedupe_on_merge()
    print("\n=== ALL TESTS PASSED ===")
