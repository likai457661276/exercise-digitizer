import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { App as AntApp, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { BrowserRouter, Navigate, NavLink, Route, Routes } from 'react-router-dom'
import {
  AppstoreOutlined, BarChartOutlined, BookOutlined, FolderOpenOutlined,
  NumberOutlined, TagsOutlined,
} from '@ant-design/icons'
import { Materials } from './Materials'
import { Workbench } from './Workbench'
import { Library, TagManager } from './Library'
import { Quality } from './Quality'
import 'antd/dist/reset.css'
import 'katex/dist/katex.min.css'
import './styles.css'

const menu = [
  { path: '/materials', label: '材料与解析', icon: <FolderOpenOutlined /> },
  { path: '/library', label: '习题资源库', icon: <BookOutlined /> },
  { path: '/tags', label: '标签管理', icon: <TagsOutlined /> },
  { path: '/quality', label: '质量评估', icon: <BarChartOutlined /> },
]

function Layout() {
  return (
    <div className="shell">
      <aside className="sidebar">
        <NavLink to="/materials" className="brand" aria-label="习题数字化引擎首页">
          <span className="brand-mark" aria-hidden="true"><NumberOutlined /></span>
          <span><strong>Exercise Digitizer</strong><small>习题数字化引擎</small></span>
        </NavLink>
        <div className="nav-label"><AppstoreOutlined /> 工作区</div>
        <nav aria-label="主导航">
          {menu.map(({ path, label, icon }) => (
            <NavLink key={path} to={path} className={({ isActive }) => isActive ? 'nav-link nav-active' : 'nav-link'}>
              {icon}<span>{label}</span>
            </NavLink>
          ))}
        </nav>
        <a className="sidebar-docs" href="/api/docs" target="_blank" rel="noreferrer">API 文档 ↗</a>
      </aside>
      <main className="application">
        <Routes>
          <Route path="/" element={<Navigate replace to="/materials" />} />
          <Route path="/materials" element={<Materials />} />
          <Route path="/materials/review/:id" element={<Workbench />} />
          <Route path="/library" element={<Library />} />
          <Route path="/tags" element={<TagManager />} />
          <Route path="/quality" element={<Quality />} />
          <Route path="*" element={<Navigate replace to="/materials" />} />
        </Routes>
      </main>
    </div>
  )
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <ConfigProvider locale={zhCN} theme={{
      token: {
        colorPrimary: '#006b5e', colorLink: '#006b5e', colorText: '#1b2e2b', colorTextSecondary: '#5a6c67',
        borderRadius: 6, fontFamily: 'Inter, -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif',
        controlHeight: 36,
      },
      components: { Table: { headerBg: '#f5f8f6', headerColor: '#52645e', borderColor: '#e6ede8' } },
    }}>
      <AntApp><BrowserRouter><Layout /></BrowserRouter></AntApp>
    </ConfigProvider>
  </StrictMode>,
)
