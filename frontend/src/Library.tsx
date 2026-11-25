import { useCallback, useState } from 'react'
import { Alert, App, Button, Drawer, Empty, Form, Input, Select, Space, Switch, Table, Tag as Badge } from 'antd'
import { DownloadOutlined, PlusOutlined } from '@ant-design/icons'
import { Link } from 'react-router-dom'
import { api, categories, contentUrl, dataOf, messageOf, useLoad, type Exercise, type Tag } from './api'
import { ExerciseHtml } from './Editor'
import { Heading } from './Materials'

export function Library() {
  const { message, modal } = App.useApp()
  const [page, setPage] = useState(1)
  const [query, setQuery] = useState('')
  const [filters, setFilters] = useState<string[]>([])
  const [selected, setSelected] = useState<Exercise>()
  const load = useCallback(async () => {
    const [library, tags] = await Promise.all([
      api.GET('/api/v1/exercises', { params: { query: { page, q: query, tag_id: filters } } }),
      api.GET('/api/v1/tags'),
    ])
    return { library: dataOf(library), tags: dataOf(tags) }
  }, [page, query, filters])
  const { value, error, reload } = useLoad(load)
  const tags = value?.tags ?? []
  const groups = Object.entries(categories).map(([category, label]) => ({
    label, options: tags.filter(tag => tag.category === category).map(tag => ({ value: tag.id, label: tag.name })),
  })).filter(group => group.options.length)

  function archive(item: Exercise) {
    modal.confirm({
      title: '归档此习题？', content: '归档后会从正式资源查询中移除，历史记录仍可追溯。',
      okText: '归档', cancelText: '取消',
      onOk: async () => {
        try {
          dataOf(await api.POST('/api/v1/exercises/{identifier}/archive', {
            params: { path: { identifier: item.id } }, body: { revision: item.revision, note: '', duration_seconds: 0 },
          }))
          setSelected(undefined)
          reload()
          void message.success('已归档')
        } catch (err) {
          void message.error(messageOf(err))
        }
      },
    })
  }

  function tagNames(ids: string[]) {
    return ids.map(id => tags.find(tag => tag.id === id)).filter(tag => !!tag)
  }

  return <section className="page">
    <Heading title="习题资源库" caption="检索已审核的习题，回看来源并导出独立资源。" />
    <div className="filters">
      <Input.Search aria-label="题干关键词" placeholder="搜索题干关键词" onSearch={next => { setPage(1); setQuery(next) }}
        allowClear className="search-input" />
      <Select aria-label="标签筛选" placeholder="按标签筛选" mode="multiple" optionFilterProp="label" options={groups} value={filters} allowClear
        onChange={next => { setPage(1); setFilters(next) }} className="tag-filter" />
    </div>
    {error && <Alert showIcon type="error" message={error} />}
    <Table rowKey="id" dataSource={value?.library.items ?? []} loading={!value && !error}
      pagination={{ total: value?.library.total, current: page, pageSize: 20, showSizeChanger: false, onChange: setPage }}
      locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无符合条件的已审核习题" /> }}
      columns={[
        { title: '题干', render: (_, item) => <button className="plain-button library-stem" onClick={() => setSelected(item)}>
          <ExerciseHtml html={item.content_html} /></button> },
        { title: '标签', width: 220, render: (_, item) => tagNames(item.tag_ids).map(tag => <Badge key={tag.id}>{tag.name}</Badge>) },
        { title: '版本', width: 90, render: (_, item) => item.revision },
        { title: '操作', width: 117, render: (_, item) => <Button type="link" onClick={() => setSelected(item)}>查看详情</Button> },
      ]} />
    <Drawer title={selected?.question_no ? `第 ${selected.question_no} 题` : '习题详情'} width={640}
      open={!!selected} onClose={() => setSelected(undefined)}>
      {selected && <>
        <Space wrap className="library-actions">
          <a href={`/api/v1/exercises/${selected.id}/export?format=zip`} download><DownloadOutlined /> 离线 ZIP</a>
          <a href={`/api/v1/exercises/${selected.id}/export?format=json`} download="exercise.json">JSON</a>
          <a href={contentUrl(selected.source.resource_id)} target="_blank" rel="noreferrer">查看原文</a>
          <Link to={`/materials/review/${selected.source.parse_run_id}?exercise=${selected.id}`}>修订习题</Link>
          <Button type="text" danger onClick={() => archive(selected)}>归档</Button>
        </Space>
        <ExerciseHtml html={selected.content_html} />
        {selected.answer_html && <><h3>答案</h3><ExerciseHtml html={selected.answer_html} /></>}
        {selected.analysis_html && <><h3>解析</h3><ExerciseHtml html={selected.analysis_html} /></>}
        <Space wrap>{tagNames(selected.tag_ids).map(tag => <Badge key={tag.id}>{tag.name}</Badge>)}</Space>
      </>}
    </Drawer>
  </section>
}

export function TagManager() {
  const { message } = App.useApp()
  const load = useCallback(async () => dataOf(await api.GET('/api/v1/tags')), [])
  const { value, error, reload } = useLoad(load)
  const [editing, setEditing] = useState<Tag | 'new'>()
  const [form] = Form.useForm<{ name: string; category: Tag['category'] }>()
  const [busy, setBusy] = useState(false)

  function start(tag: Tag | 'new') {
    form.resetFields()
    if (tag !== 'new') form.setFieldsValue(tag)
    setEditing(tag)
  }

  async function updateTag(formValues: { name: string; category: Tag['category'] }) {
    setBusy(true)
    try {
      if (editing === 'new') {
        dataOf(await api.POST('/api/v1/tags', { body: formValues }))
      } else if (editing) {
        dataOf(await api.PATCH('/api/v1/tags/{identifier}', {
          params: { path: { identifier: editing.id } }, body: { name: formValues.name },
        }))
      }
      setEditing(undefined)
      reload()
      void message.success('标签已保存')
    } catch (err) {
      void message.error(messageOf(err))
    } finally {
      setBusy(false)
    }
  }

  async function toggle(tag: Tag, active: boolean) {
    try {
      dataOf(await api.PATCH('/api/v1/tags/{identifier}', {
        params: { path: { identifier: tag.id } }, body: { active },
      }))
      reload()
    } catch (err) {
      void message.error(messageOf(err))
    }
  }

  return <section className="page">
    <Heading title="标签管理" caption="维护审核和资源筛选共用的标签。"
      extra={<Button type="primary" icon={<PlusOutlined />} onClick={() => start('new')}>新增标签</Button>} />
    {error && <Alert showIcon type="error" message={error} />}
    <Table rowKey="id" dataSource={value ?? []} pagination={{ pageSize: 18, hideOnSinglePage: true }}
      columns={[
        { title: '名称', dataIndex: 'name' },
        { title: '类别', dataIndex: 'category', render: (category: Tag['category']) => categories[category] },
        { title: '启用', width: 110, render: (_, tag) => <Switch checked={tag.active} aria-label={`启用 ${tag.name}`}
          onChange={active => toggle(tag, active)} /> },
        { title: '操作', width: 100, render: (_, tag) => <Button type="link" onClick={() => start(tag)}>编辑</Button> },
      ]} />
    <Drawer title={editing === 'new' ? '新增标签' : '编辑标签'} open={!!editing} onClose={() => setEditing(undefined)} width={380}>
      <Form form={form} layout="vertical" onFinish={updateTag}>
        <Form.Item name="category" label="类别" rules={[{ required: true }]}><Select disabled={editing !== 'new'}
          options={Object.entries(categories).map(([value, label]) => ({ value, label }))} /></Form.Item>
        <Form.Item name="name" label="名称" rules={[{ required: true, whitespace: true }]}><Input maxLength={100} /></Form.Item>
        <Button type="primary" htmlType="submit" loading={busy}>保存标签</Button>
      </Form>
    </Drawer>
  </section>
}
