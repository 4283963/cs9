import React, { useState, useRef, useCallback } from 'react'
import SparkMD5 from 'spark-md5'

const CHUNK_SIZE = 2 * 1024 * 1024

function formatSize(bytes) {
  if (bytes < 1024) return bytes + ' B'
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(2) + ' KB'
  if (bytes < 1024 * 1024 * 1024)
    return (bytes / (1024 * 1024)).toFixed(2) + ' MB'
  return (bytes / (1024 * 1024 * 1024)).toFixed(2) + ' GB'
}

function calculateFileMD5(file, onProgress) {
  return new Promise((resolve, reject) => {
    const blobSlice =
      File.prototype.slice ||
      File.prototype.mozSlice ||
      File.prototype.webkitSlice
    const chunks = Math.ceil(file.size / CHUNK_SIZE)
    let currentChunk = 0
    const spark = new SparkMD5.ArrayBuffer()
    const fileReader = new FileReader()

    fileReader.onload = (e) => {
      spark.append(e.target.result)
      currentChunk++

      if (currentChunk < chunks) {
        if (onProgress) onProgress(Math.round((currentChunk / chunks) * 100))
        loadNext()
      } else {
        if (onProgress) onProgress(100)
        resolve(spark.end())
      }
    }

    fileReader.onerror = () => {
      reject(new Error('MD5 calculation failed'))
    }

    function loadNext() {
      const start = currentChunk * CHUNK_SIZE
      const end = Math.min(start + CHUNK_SIZE, file.size)
      fileReader.readAsArrayBuffer(blobSlice.call(file, start, end))
    }

    loadNext()
  })
}

function App() {
  const [file, setFile] = useState(null)
  const [fileMD5, setFileMD5] = useState(null)
  const [md5Progress, setMd5Progress] = useState(0)
  const [isCalculatingMD5, setIsCalculatingMD5] = useState(false)
  const [isQuickUploaded, setIsQuickUploaded] = useState(false)
  const [uploadKey, setUploadKey] = useState(null)
  const [totalChunks, setTotalChunks] = useState(0)
  const [chunkStatus, setChunkStatus] = useState([])
  const [uploading, setUploading] = useState(false)
  const [progress, setProgress] = useState(0)
  const [message, setMessage] = useState(null)
  const [logs, setLogs] = useState([])
  const [isDragging, setIsDragging] = useState(false)

  const abortRef = useRef(false)
  const fileInputRef = useRef(null)

  const addLog = useCallback((text, type = 'info') => {
    const time = new Date().toLocaleTimeString()
    setLogs((prev) => [...prev, { text: `[${time}] ${text}`, type }].slice(-100))
  }, [])

  const showMessage = useCallback((text, type = 'info') => {
    setMessage({ text, type })
  }, [])

  const handleFileSelect = (selectedFile) => {
    if (!selectedFile) return
    setFile(selectedFile)
    const chunks = Math.ceil(selectedFile.size / CHUNK_SIZE)
    setTotalChunks(chunks)
    setChunkStatus(Array(chunks).fill('pending'))
    setProgress(0)
    setMessage(null)
    setLogs([])
    setUploadKey(null)
    setFileMD5(null)
    setMd5Progress(0)
    setIsCalculatingMD5(false)
    setIsQuickUploaded(false)
    addLog(
      `文件已选择: ${selectedFile.name} (${formatSize(
        selectedFile.size
      )}), 共 ${chunks} 个分片`,
      'info'
    )
  }

  const onInputChange = (e) => {
    handleFileSelect(e.target.files[0])
  }

  const onDrop = (e) => {
    e.preventDefault()
    setIsDragging(false)
    handleFileSelect(e.dataTransfer.files[0])
  }

  const sliceFile = (file, index) => {
    const start = index * CHUNK_SIZE
    const end = Math.min(start + CHUNK_SIZE, file.size)
    return file.slice(start, end)
  }

  const checkUploadedChunks = async (selectedFile) => {
    try {
      const params = new URLSearchParams({
        filename: selectedFile.name,
        file_size: String(selectedFile.size),
      })
      const res = await fetch(`/api/upload/status?${params.toString()}`)
      const data = await res.json()
      if (data.upload_key) setUploadKey(data.upload_key)
      addLog(
        `查询上传状态: 已上传 ${data.uploaded_chunks?.length || 0} 个分片, 目录=${
          data.upload_key
        }`,
        'info'
      )
      return data.uploaded_chunks || []
    } catch (err) {
      addLog(`查询上传状态失败: ${err.message}`, 'error')
      return []
    }
  }

  const tryQuickUpload = async (selectedFile, md5) => {
    try {
      const formData = new FormData()
      formData.append('md5', md5)
      formData.append('file_size', String(selectedFile.size))
      formData.append('filename', selectedFile.name)

      const res = await fetch('/api/upload/quick', {
        method: 'POST',
        body: formData,
      })

      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`)
      }

      return await res.json()
    } catch (err) {
      addLog(`秒传接口调用失败: ${err.message}`, 'error')
      throw err
    }
  }

  const uploadChunk = async (selectedFile, index, blob, total) => {
    const formData = new FormData()
    formData.append('filename', selectedFile.name)
    formData.append('file_size', String(selectedFile.size))
    formData.append('chunk_index', index)
    formData.append('total_chunks', total)
    formData.append('file', blob, `chunk_${index}`)

    const res = await fetch('/api/upload/chunk', {
      method: 'POST',
      body: formData,
    })

    if (!res.ok) {
      throw new Error(`HTTP ${res.status}`)
    }
    return await res.json()
  }

  const mergeChunks = async (selectedFile, total) => {
    const formData = new FormData()
    formData.append('filename', selectedFile.name)
    formData.append('file_size', String(selectedFile.size))
    formData.append('total_chunks', total)

    const res = await fetch('/api/upload/merge', {
      method: 'POST',
      body: formData,
    })

    if (!res.ok) {
      const err = await res.json().catch(() => ({}))
      throw new Error(err.detail || `HTTP ${res.status}`)
    }
    return await res.json()
  }

  const startUpload = async () => {
    if (!file) return

    setUploading(true)
    abortRef.current = false
    setMessage(null)

    try {
      if (!fileMD5 && !isQuickUploaded) {
        setIsCalculatingMD5(true)
        showMessage('正在计算文件 MD5...', 'info')
        addLog(`开始计算文件 MD5 (分 ${totalChunks} 片读取)`, 'info')
        try {
          const md5 = await calculateFileMD5(file, (p) => {
            setMd5Progress(p)
          })
          setFileMD5(md5)
          addLog(`文件 MD5 计算完成: ${md5}`, 'info')
        } finally {
          setIsCalculatingMD5(false)
        }
      }

      if (fileMD5 && !isQuickUploaded) {
        showMessage('正在检查秒传...', 'info')
        addLog(`调用秒传接口，MD5=${fileMD5}`, 'info')
        const quickResult = await tryQuickUpload(file, fileMD5)

        if (quickResult.status === 'success' && quickResult.quick_upload) {
          addLog(
            `⚡ 秒传成功！文件已存在（引用计数 ${quickResult.ref_count}），跳过所有分片`,
            'success'
          )
          setIsQuickUploaded(true)
          setChunkStatus(Array(totalChunks).fill('done'))
          setProgress(100)
          showMessage('⚡ 秒传成功！此文件已存在，无需重复上传', 'success')
          setUploading(false)
          return
        } else {
          addLog('无匹配文件，进入正常分片上传流程', 'info')
        }
      }

      setProgress(0)
      showMessage('正在上传...', 'info')

      const uploaded = await checkUploadedChunks(file)
      const uploadedSet = new Set(uploaded)
      const newStatus = [...chunkStatus]
      uploaded.forEach((idx) => {
        if (idx < newStatus.length) newStatus[idx] = 'done'
      })
      setChunkStatus(newStatus)

      let doneCount = uploaded.length

      for (let i = 0; i < totalChunks; i++) {
        if (abortRef.current) {
          addLog('上传已中止', 'error')
          showMessage('上传已中止', 'error')
          return
        }

        if (uploadedSet.has(i)) {
          addLog(`分片 ${i} 已存在，跳过 (断点续传)`, 'info')
          continue
        }

        setChunkStatus((prev) => {
          const next = [...prev]
          next[i] = 'uploading'
          return next
        })

        const blob = sliceFile(file, i)
        addLog(`上传分片 ${i}/${totalChunks - 1} (${formatSize(blob.size)})`, 'info')

        try {
          await uploadChunk(file, i, blob, totalChunks)
          doneCount++
          setChunkStatus((prev) => {
            const next = [...prev]
            next[i] = 'done'
            return next
          })
          setProgress(Math.round((doneCount / totalChunks) * 100))
          addLog(`分片 ${i} 上传成功`, 'success')
        } catch (err) {
          setChunkStatus((prev) => {
            const next = [...prev]
            next[i] = 'error'
            return next
          })
          addLog(`分片 ${i} 上传失败: ${err.message}`, 'error')
          showMessage(`分片 ${i} 上传失败: ${err.message}`, 'error')
          setUploading(false)
          return
        }
      }

      addLog('所有分片上传完成，开始合并...', 'info')
      showMessage('正在合并文件...', 'info')

      const mergeResult = await mergeChunks(file, totalChunks)
      if (mergeResult.deduplicated) {
        addLog(
          `合并完成，发现服务端已有相同文件 (引用计数 ${mergeResult.ref_count})，已自动去重`,
          'success'
        )
      } else {
        addLog(`文件合并成功: ${mergeResult.saved_path}`, 'success')
      }
      setProgress(100)
      showMessage('文件上传并合并成功！', 'success')
    } catch (err) {
      addLog(`上传过程出错: ${err.message}`, 'error')
      showMessage(`上传失败: ${err.message}`, 'error')
    } finally {
      setUploading(false)
    }
  }

  const cancelUpload = () => {
    abortRef.current = true
  }

  const resetAll = () => {
    setFile(null)
    setFileMD5(null)
    setMd5Progress(0)
    setIsCalculatingMD5(false)
    setIsQuickUploaded(false)
    setUploadKey(null)
    setTotalChunks(0)
    setChunkStatus([])
    setUploading(false)
    setProgress(0)
    setMessage(null)
    setLogs([])
    abortRef.current = false
    if (fileInputRef.current) fileInputRef.current.value = ''
  }

  return (
    <div className="app-container">
      <h1>☁️ 云盘大文件上传</h1>
      <p className="subtitle">
        支持 2MB 分片上传 · 断点续传 · ⚡秒传去重 · 自动合并
      </p>

      <div
        className={`upload-area ${isDragging ? 'dragging' : ''}`}
        onClick={() => fileInputRef.current?.click()}
        onDragOver={(e) => {
          e.preventDefault()
          setIsDragging(true)
        }}
        onDragLeave={() => setIsDragging(false)}
        onDrop={onDrop}
      >
        <div className="upload-icon">📤</div>
        <p>点击或拖拽文件到此处上传</p>
        <p style={{ color: '#aaa', fontSize: 12 }}>
          单分片 2MB，支持超大文件断点续传和秒传
        </p>
      </div>
      <input
        ref={fileInputRef}
        type="file"
        className="file-input"
        onChange={onInputChange}
      />

      {file && (
        <>
          <div className="file-info">
            <div className="file-info-row">
              <span>文件名</span>
              <span>{file.name}</span>
            </div>
            <div className="file-info-row">
              <span>文件大小</span>
              <span>{formatSize(file.size)}</span>
            </div>
            <div className="file-info-row">
              <span>分片总数</span>
              <span>
                {totalChunks} × {formatSize(CHUNK_SIZE)}
              </span>
            </div>
            <div className="file-info-row">
              <span>文件 MD5</span>
              <span style={{ fontSize: 12, fontFamily: 'monospace' }}>
                {fileMD5 ||
                  (isCalculatingMD5
                    ? `计算中... ${md5Progress}%`
                    : '待计算')}
              </span>
            </div>
            {isQuickUploaded && (
              <div className="file-info-row">
                <span>上传方式</span>
                <span style={{ color: '#28a745', fontWeight: 600 }}>
                  ⚡ 秒传成功 (0 字节上传)
                </span>
              </div>
            )}
          </div>

          <div className="progress-container">
            <div className="progress-label">
              <span>
                {isQuickUploaded
                  ? '秒传完成'
                  : isCalculatingMD5
                  ? 'MD5 计算进度'
                  : '上传进度'}
              </span>
              <span>
                {isQuickUploaded
                  ? '100%'
                  : isCalculatingMD5
                  ? `${md5Progress}%`
                  : `${progress}%`}
              </span>
            </div>
            <div className="progress-bar">
              <div
                className={`progress-fill ${isQuickUploaded ? 'quick' : ''}`}
                style={{
                  width: `${
                    isQuickUploaded
                      ? 100
                      : isCalculatingMD5
                      ? md5Progress
                      : progress
                  }%`,
                }}
              ></div>
            </div>
          </div>

          {chunkStatus.length > 0 && (
            <div className="chunk-status">
              {chunkStatus.map((status, idx) => (
                <div
                  key={idx}
                  className={`chunk-item ${status}`}
                  title={`chunk_${idx}: ${status}`}
                >
                  {idx}
                </div>
              ))}
            </div>
          )}

          <div className="button-group">
            <button
              className="btn btn-primary"
              onClick={startUpload}
              disabled={uploading || progress === 100 || isQuickUploaded}
            >
              {isQuickUploaded
                ? '⚡ 秒传完成'
                : uploading
                ? isCalculatingMD5
                  ? `计算 MD5 ${md5Progress}%`
                  : '上传中...'
                : progress === 100
                ? '已完成'
                : fileMD5
                ? '开始上传'
                : '计算 MD5 并上传'}
            </button>
            {uploading ? (
              <button
                className="btn btn-secondary"
                onClick={cancelUpload}
                disabled={!uploading}
              >
                中止
              </button>
            ) : (
              <button
                className="btn btn-secondary"
                onClick={resetAll}
                disabled={uploading}
              >
                重置
              </button>
            )}
          </div>
        </>
      )}

      {message && (
        <div className={`status-message ${message.type}`}>{message.text}</div>
      )}

      {logs.length > 0 && (
        <div className="log-panel">
          {logs.map((log, idx) => (
            <div key={idx} className={`log-line ${log.type}`}>
              {log.text}
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

export default App
