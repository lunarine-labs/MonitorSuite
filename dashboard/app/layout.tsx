import type { Metadata } from "next";
import { headers } from "next/headers";
import "./globals.css";

export async function generateMetadata(): Promise<Metadata> {
  const requestHeaders = await headers();
  const host = requestHeaders.get("host") || "127.0.0.1:13000";
  const protocol = requestHeaders.get("x-forwarded-proto") || "http";
  const origin = protocol + "://" + host;
  const title = "MonitorSuite｜本机统一监控中心";
  const description = "三套监控共振于此：开播、动态、录制的实时信号，每一次改变都有回程。";
  return {
    metadataBase: new URL(origin),
    title,
    description,
    icons: { icon: "/brand-avatar.webp", shortcut: "/brand-avatar.webp" },
    openGraph: {
      title,
      description,
      type: "website",
      url: origin,
      images: [{ url: new URL("/og.jpg", origin).toString(), width: 1265, height: 711, alt: "MonitorSuite 本机统一监控中心" }],
    },
    twitter: {
      card: "summary_large_image",
      title,
      description,
      images: [new URL("/og.jpg", origin).toString()],
    },
  };
}

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="zh-CN" data-theme="dark" suppressHydrationWarning>
      <head>
        <script
          dangerouslySetInnerHTML={{
            __html:
              "try{var t=localStorage.getItem('monitor-theme');if(t==='light'||t==='dark'||t==='pink'){document.documentElement.dataset.theme=t;}}catch(e){}",
          }}
        />
      </head>
      <body>{children}</body>
    </html>
  );
}
