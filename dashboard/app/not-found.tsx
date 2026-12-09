import Link from "next/link";

// 404 边界页：路径不存在时兜底，风格与全站术语保持一致。
export default function NotFound() {
  return (
    <main className="boundary-page">
      <p className="boundary-eyebrow">SIGNAL LOST · 404</p>
      <h1>这条路径没有信号</h1>
      <p className="boundary-copy">你要找的页面不在任何一条监控线上，可能已被移动或从未存在。</p>
      <nav className="boundary-actions">
        <Link className="primary-button" href="/">回到总览</Link>
        <a className="secondary-button" href="/hub">前往订阅页</a>
      </nav>
    </main>
  );
}
