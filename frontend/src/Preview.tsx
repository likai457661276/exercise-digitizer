import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Space, Spin } from 'antd'
import { LeftOutlined, MinusOutlined, PlusOutlined, RightOutlined } from '@ant-design/icons'
import { getDocument, GlobalWorkerOptions, type PDFDocumentProxy, type RenderTask } from 'pdfjs-dist'
import workerSrc from 'pdfjs-dist/build/pdf.worker.min.mjs?url'
import { contentUrl, messageOf, type Material } from './api'

GlobalWorkerOptions.workerSrc = workerSrc

export function Preview({ material, page, boxes, onPage }: {
  material: Material
  page: number
  boxes: Record<string, number[]>
  onPage: (page: number) => void
}) {
  const isPdf = material.mime_type === 'application/pdf'
  const canvas = useRef<HTMLCanvasElement>(null)
  const [pdf, setPdf] = useState<PDFDocumentProxy>()
  const [error, setError] = useState<string>()
  const [zoom, setZoom] = useState(100)
  const [rendering, setRendering] = useState(false)
  const url = contentUrl(material.id)

  useEffect(() => {
    if (!isPdf) return
    let active = true
    setPdf(undefined)
    setError(undefined)
    const loading = getDocument({
      url, cMapUrl: '/pdfjs/cmaps/', cMapPacked: true, wasmUrl: '/pdfjs/wasm/',
      standardFontDataUrl: '/pdfjs/standard_fonts/',
    })
    void loading.promise.then(value => { if (active) setPdf(value) })
      .catch(err => { if (active) setError(messageOf(err)) })
    return () => {
      active = false
      void loading.destroy()
    }
  }, [isPdf, url])

  useEffect(() => {
    if (!pdf || !canvas.current) return
    let active = true
    let task: RenderTask | undefined
    const target = canvas.current
    setRendering(true)
    setError(undefined)
    void pdf.getPage(page).then(value => {
      if (!active) return
      const viewport = value.getViewport({ scale: zoom / 80 })
      target.width = viewport.width
      target.height = viewport.height
      task = value.render({ canvas: target, viewport })
      return task.promise
    }).catch(err => {
      if (active) setError(messageOf(err))
    }).finally(() => { if (active) setRendering(false) })
    return () => {
      active = false
      task?.cancel()
    }
  }, [pdf, page, zoom])

  return (
    <section className="preview-panel" aria-label="原始材料">
      <div className="panel-bar">
        <h2>原始材料</h2>
        <Space size={4}>
          <Button type="text" size="small" disabled={page <= 1} icon={<LeftOutlined />} aria-label="上一页" onClick={() => onPage(page - 1)} />
          <span className="tabular">{page} / {material.page_count ?? 1}</span>
          <Button type="text" size="small" disabled={page >= (material.page_count ?? 1)} icon={<RightOutlined />} aria-label="下一页" onClick={() => onPage(page + 1)} />
        </Space>
        <Space size={3}>
          <Button type="text" size="small" disabled={zoom <= 75} icon={<MinusOutlined />} aria-label="缩小" onClick={() => setZoom(zoom - 25)} />
          <span className="tabular">{zoom}%</span>
          <Button type="text" size="small" disabled={zoom >= 200} icon={<PlusOutlined />} aria-label="放大" onClick={() => setZoom(zoom + 25)} />
        </Space>
      </div>
      <div className="preview-viewport">
        {error && <Alert type="error" showIcon message={error} />}
        {isPdf && !error && (!pdf || rendering) && <Spin className="preview-loading" />}
        <div className="paper" style={{ width: `${zoom}%`, visibility: !error ? 'visible' : 'hidden' }}>
          {isPdf ? <canvas ref={canvas} aria-label={`PDF 第 ${page} 页`} />
            : <img src={url} alt={material.original_name} onError={() => setError('无法读取原始图片。')} />}
          {(!isPdf || (pdf && !rendering)) && Object.entries(boxes).map(([id, box]) => {
            const [p, x1, y1, x2, y2] = box
            return p === page && <span key={id} className="preview-box" aria-hidden="true"
              style={{ left: `${x1 * 100}%`, top: `${y1 * 100}%`, width: `${(x2 - x1) * 100}%`, height: `${(y2 - y1) * 100}%` }} />
          })}
        </div>
      </div>
    </section>
  )
}
