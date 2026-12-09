"use client";

import Link from "next/link";

// 错误边界页：渲染异常时兜底，避免裸露框架默认错误。
export default function ErrorBoundary({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <main className="boundary-page">
      <p className="boundary-eyebrow">SIGNAL INTERRUPTED</p>
      <h1>这一页刚才没能稳定抵达</h1>
      <p className="boundary-copy">页面渲染出了点岔子，数据本身通常安然无恙。可以先重试一次，不行就回总览重新出发。</p>
      {error?.digest && <p className="boundary-digest">诊断编号：{error.digest}</p>}
      <nav className="boundary-actions">
        <button className="primary-button" type="button" onClick={() => reset()}>再试一次</button>
        <Link className="secondary-button" href="/" prefetch={false} onNavigate={event => {
          event.preventDefault();
          window.location.assign("/");
        }}>回到总览</Link>
      </nav>
    </main>
  );
}
