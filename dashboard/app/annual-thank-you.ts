import type { AnnualReportData } from "./annual-rewind";

export function buildAnnualThankYou(report: AnnualReportData) {
  const signature = report.stats.topDynamicAuthor?.name || "这一年的直播间";
  const hasActivity = report.stats.liveSessions > 0 || report.stats.dynamicCount > 0;
  const firstParagraph = hasActivity
    ? `${report.year} 年，这个直播间一共亮起过 ${report.stats.liveSessions} 次，留下了 ${report.stats.dynamicCount} 条动态。按下开播键的瞬间，我从来不知道谁会来，但你每一次路过，都替普通的日子按下了存档键。`
    : `${report.year} 年的存档还很轻。也许我们只是擦肩，也许剧情还没来得及展开，但安静流过的时间，同样值得一格存档位。`;
  const finalParagraph = report.status === "draft"
    ? "今年的故事还在连载中。下次更新时，希望你仍然可以随时上线，也可以随时离开——这里不设强制剧情。"
    : "这一季完结了，但一起亮起过的时刻都已存档。新的一年，愿你继续遇见值得停留的光。";
  return {
    signature,
    greeting: "给这一年里，曾在弹幕那头停留过的你：",
    paragraphs: [
      firstParagraph,
      "谢谢你把一段时间留在这里。无论是全程陪跑的一整场，还是切进来看一眼的三十秒，有你在，信号就不是单机的。",
      finalParagraph,
    ],
  };
}
