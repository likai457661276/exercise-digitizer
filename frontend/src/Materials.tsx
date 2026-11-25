import { useCallback, useEffect, useRef, useState } from 'react'
import { Alert, App, Button, Drawer, Empty, List, Space, Table, Tag, Tooltip } from 'antd'
import { FileImageOutlined, FilePdfOutlined, FileWordOutlined, InboxOutlined, PlusOutlined } from '@ant-design/icons'
import { Link } from 'react-router-dom'
import {
  api, contentUrl, dataOf, dateLabel, messageOf, pendingRun, sizeLabel, statuses, useLoad,
  type Material, type Run,
} from './api'

export function RunState({ run }: { run: Run }) {
  const color = run.status === 'succeeded' ? 'green' : run.status === 'failed' ? 'red' : 'processing'
  return <Tag className="state-tag" color={color}>{statuses[run.status] ?? run.status}</Tag>
}

export function Heading({ title, caption, extra }: { title: string; caption?: string; extra?: React.ReactNode }) {
  return (
    <header className="page-heading">
      <div><h1>{title}</h1>{caption && <p>{caption}</p>}</div>
      {extra}
    </header>
  )
}

export function Materials() {
  const { message, modal } = App.useApp()
  const input = useRef<HTMLInputElement>(null)
  const [busy, setBusy] = useState(false)
  const [dragging, setDragging] = useState(false)
  const [history, setHistory] = useState<Material>()
  const load = useCallback(async () => {
    const [materials, response] = await Promise.all([api.GET('/api/v1/resources'), api.GET('/api/v1/parse-runs')])
    return { materials: dataOf(materials), runs: dataOf(response) }
  }, [])
  const { value, error, reload } = useLoad(load, 3000)

  const submit = useCallback(async (file: File) => {
    if (busy) return
    setBusy(true)
    try {
      const resource = dataOf(await api.POST('/api/v1/resources', {
        body: { file: file.name }, bodySerializer: () => {
          const form = new FormData()
          form.append('file', file)
          return form
        },
      }))
      dataOf(await api.POST('/api/v1/parse-runs', { body: { source_resource_id: resource.id, mode: 'parse' } }))
      void message.success('已上传并加入解析队列')
    } catch (err) {
      void message.error(messageOf(err))
    } finally {
      setBusy(false)
      reload()
    }
  }, [busy, message, reload])

  useEffect(() => {
    function paste(event: ClipboardEvent) {
      if ((event.target as HTMLElement | null)?.closest('input, textarea, [contenteditable]')) return
      const file = Array.from(event.clipboardData?.files ?? []).find(item => /image\/(png|jpeg)/.test(item.type))
      if (file) {
        event.preventDefault()
        void submit(new File([file], `截图-${Date.now()}.${file.type === 'image/jpeg' ? 'jpg' : 'png'}`, { type: file.type }))
      }
    }
    document.addEventListener('paste', paste)
    return () => document.removeEventListener('paste', paste)
  }, [submit])

  async function queue(material: Material, previous?: Run, reprocess = false) {
    setBusy(true)
    try {
      dataOf(await api.POST('/api/v1/parse-runs', { body: {
        source_resource_id: material.id, parent_run_id: previous?.id, mode: reprocess ? 'reprocess' : 'parse',
      } }))
      void message.success(reprocess ? '已加入重新切题队列' : '已加入解析队列')
      reload()
    } catch (err) {
      void message.error(messageOf(err))
    } finally {
      setBusy(false)
    }
  }

  function remove(material: Material) {
    modal.confirm({
      title: '删除这条导入记录？',
      content: <>「{material.original_name}」将从导入记录移除。原件、解析记录和已入库习题仍可追溯。</>,
      okText: '删除', cancelText: '取消', okButtonProps: { danger: true },
      onOk: async () => {
        try {
          dataOf(await api.DELETE('/api/v1/resources/{identifier}', {
            params: { path: { identifier: material.id } },
          }))
          setHistory(current => current?.id === material.id ? undefined : current)
          void message.success('已删除导入记录')
        } catch (err) {
          void message.error(messageOf(err))
        } finally {
          reload()
        }
      },
    })
  }

  const rows = (value?.materials ?? []).map(material => ({
    ...material, runs: (value?.runs ?? []).filter(run => run.source_resource_id === material.id),
  }))
  const historyRuns = history ? rows.find(row => row.id === history.id)?.runs ?? [] : []

  return (
    <section className="page">
      <Heading title="材料与解析" caption="导入截图或试卷，识别文字、公式与配图。"
        extra={<Button type="primary" icon={<PlusOutlined />} loading={busy} onClick={() => input.current?.click()}>导入材料</Button>} />
      <input ref={input} type="file" accept=".png,.jpg,.jpeg,.pdf,.docx" aria-label="上传材料" hidden
        onChange={event => { const file = event.target.files?.[0]; event.target.value = ''; if (file) void submit(file) }} />
      <div className={`import-zone ${dragging ? 'dragging' : ''}`}
        onDragOver={event => { event.preventDefault(); setDragging(true) }}
        onDragLeave={() => setDragging(false)}
        onDrop={event => {
          event.preventDefault()
          setDragging(false)
          const file = event.dataTransfer.files[0]
          if (file) void submit(file)
        }}>
        <span className="import-icon" aria-hidden="true"><InboxOutlined /></span>
        <div><strong>拖入文件或粘贴截图</strong><p>支持 PNG、JPEG、PDF、DOCX。导入后自动提交 MinerU 进行 OCR。</p></div>
        <Button loading={busy} onClick={() => input.current?.click()}>选择文件</Button>
      </div>
      {error && <Alert showIcon type="error" message={error} />}
      <div className="section-heading"><h2>导入记录</h2><span>{rows.length} 份材料</span></div>
      <Table rowKey="id" dataSource={rows} loading={!value && !error} pagination={{ pageSize: 10, hideOnSinglePage: true }}
        locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="还没有导入记录" /> }}
        columns={[
          { title: '材料', render: (_, row) => (
            <div className="file-cell">
              <span className="type-icon">{row.mime_type === 'application/pdf' ? <FilePdfOutlined /> :
                row.original_name.toLowerCase().endsWith('.docx') ? <FileWordOutlined /> : <FileImageOutlined />}</span>
              <div><a href={contentUrl(row.id)} target="_blank" rel="noreferrer">{row.original_name}</a>
                <small>{sizeLabel(row.size)} · {row.page_count ? `${row.page_count} 页` : '页数待解析'}</small></div>
            </div>
          ) },
          { title: '导入时间', dataIndex: 'created_at', width: 124, render: dateLabel },
          { title: '最新解析', width: 180, render: (_, row) => row.runs[0] ? (
            <div><RunState run={row.runs[0]} />{row.runs[0].error &&
              <small className="row-error">{String(row.runs[0].error.message)}</small>}</div>
          ) : '待解析' },
          { title: '操作', width: 250, render: (_, row) => {
            const run = row.runs[0]
            const parsing = row.runs.some(pendingRun)
            return <Space size={8} wrap>
              {run?.status === 'succeeded' && <Link to={`/materials/review/${run.id}`}>校验习题</Link>}
              {(!run || run.status === 'failed') && <Button size="small" loading={busy} onClick={() => queue(row, run)}>
                {run ? '重试' : '开始解析'}
              </Button>}
              {run && <Button type="link" size="small" onClick={() => setHistory(row)}>解析记录</Button>}
              <Tooltip title={parsing ? '解析结束后可删除' : undefined}>
                <span><Button type="text" danger size="small" disabled={parsing} onClick={() => remove(row)}>删除</Button></span>
              </Tooltip>
            </Space>
          } },
        ]} />
      <Drawer title={history?.original_name} open={!!history} onClose={() => setHistory(undefined)} width={510}>
        <List dataSource={historyRuns} renderItem={run => <List.Item
          actions={[
            run.status === 'succeeded' && <Link key="review" to={`/materials/review/${run.id}`}>校验</Link>,
            !pendingRun(run) && run.raw_resource_id && <Button key="reprocess" type="link" size="small" loading={busy}
              onClick={() => { if (history) void queue(history, run, true) }}>重新切题</Button>,
            run.raw_resource_id && <a key="raw" href={contentUrl(run.raw_resource_id)}>原始结果</a>,
          ].filter(Boolean)}>
          <List.Item.Meta title={<RunState run={run} />}
            description={<>{dateLabel(run.created_at)} · {String(run.config.model_version ?? '默认模型')}
              {run.config.is_ocr === true && ' · OCR'}
              {run.error && <small className="row-error">{String(run.error.message)}</small>}</>} />
        </List.Item>} />
      </Drawer>
    </section>
  )
}
