'use client';

import React, { useEffect, useState } from 'react';
import { toPng } from 'html-to-image';
import { getTeamLogo, LEAGUE_LOGO } from '@/lib/teamLogos';

export const TEAM_LOGO_MAP: Record<string, string> = {
  新北國王: 'kings',
  臺北台新戰神: 'mars',
  新北中信特攻: 'dea',
  桃園台啤永豐雲豹: 'leopards',
  新竹御嵿攻城獅: 'lioneers',
  福爾摩沙夢想家: 'dreamers',
  高雄全家海神: 'aquas',
};

/**
 * 圓形 ADV STATS 品牌 Logo（使用 /logos/tpbl.jpg，支援 Canvas / PNG 匯出）
 */
export function AdvStatsCircleLogo({ size = 46 }: { size?: number }) {
  return (
    <div
      style={{ width: size, height: size }}
      className="rounded-full shrink-0 flex items-center justify-center shadow-lg shadow-[#FF9100]/20 overflow-hidden bg-[#0E1117] border border-[#FF9100]/60"
    >
      <img
        src="/logos/tpbl.jpg"
        alt="TPBL AdvStats Pro"
        crossOrigin="anonymous"
        decoding="sync"
        loading="eager"
        className="w-full h-full object-cover object-center"
      />
    </div>
  );
}

/**
 * 支援離線/Canvas 匯出的球隊 Logo（含 .jpg -> .png -> 文字 fallback）
 */
export function CardTeamLogo({
  teamName,
  color,
  sizeClass = 'w-16 h-16',
}: {
  teamName: string;
  color: string;
  sizeClass?: string;
}) {
  const resolvedLogo = getTeamLogo(teamName);
  const [src, setSrc] = useState<string>(resolvedLogo);
  const [hasError, setHasError] = useState(false);

  useEffect(() => {
    setSrc(getTeamLogo(teamName));
    setHasError(false);
  }, [teamName]);

  if (hasError) {
    return (
      <div
        className={`${sizeClass} rounded-2xl bg-[#161B22] border-2 flex items-center justify-center p-2 text-center shadow-lg font-black text-base shrink-0`}
        style={{ borderColor: color, color }}
      >
        {teamName.slice(-2)}
      </div>
    );
  }

  return (
    <div
      className={`${sizeClass} rounded-2xl bg-[#161B22] border-2 p-2 flex items-center justify-center shrink-0 shadow-lg overflow-hidden`}
      style={{ borderColor: `${color}66` }}
    >
      <img
        src={src}
        alt={teamName}
        crossOrigin="anonymous"
        decoding="sync"
        loading="eager"
        className="w-full h-full object-contain rounded-xl"
        onError={() => {
          if (src !== LEAGUE_LOGO) {
            setSrc(LEAGUE_LOGO);
          } else {
            setHasError(true);
          }
        }}
      />
    </div>
  );
}

/**
 * 支援 Canvas 匯出的球員頭像（/players/{name}.png -> /players/player.png -> 姓名縮寫）
 */
export function CardPlayerAvatar({
  playerName,
  accentColor,
  sizeClass = 'w-20 h-20',
}: {
  playerName: string;
  accentColor: string;
  sizeClass?: string;
}) {
  const cleanName = (playerName || '').trim();
  const [src, setSrc] = useState(`/players/${encodeURIComponent(cleanName)}.png`);
  const [failedAll, setFailedAll] = useState(false);

  useEffect(() => {
    setSrc(`/players/${encodeURIComponent(cleanName)}.png`);
    setFailedAll(false);
  }, [cleanName]);

  if (!cleanName || failedAll) {
    return (
      <div
        className={`${sizeClass} rounded-2xl bg-[#0E1117] border-2 flex items-center justify-center font-black text-lg shrink-0 shadow-lg`}
        style={{ borderColor: accentColor, color: accentColor }}
      >
        {cleanName.slice(0, 2) || '?'}
      </div>
    );
  }

  return (
    <div
      className={`${sizeClass} rounded-2xl bg-[#0E1117] border-2 overflow-hidden shrink-0 shadow-lg flex items-end justify-center`}
      style={{ borderColor: `${accentColor}88` }}
    >
      <img
        src={src}
        alt={cleanName}
        crossOrigin="anonymous"
        decoding="sync"
        loading="eager"
        className="w-full h-full object-cover object-top"
        onError={() => {
          if (!src.endsWith('/players/player.png')) {
            setSrc('/players/player.png');
          } else {
            setFailedAll(true);
          }
        }}
      />
    </div>
  );
}

/**
 * 計算雙色對比條寬度（保留 5%~95% 安全視覺邊界）
 */
export const calcDualBarWidths = (valA: number, valB: number): [number, number] => {
  const safeA = Number.isFinite(valA) && valA > 0 ? valA : 0;
  const safeB = Number.isFinite(valB) && valB > 0 ? valB : 0;
  const sum = safeA + safeB;
  if (sum <= 0) return [50, 50];
  const widthA = Math.min(95, Math.max(5, (safeA / sum) * 100));
  return [widthA, 100 - widthA];
};

/**
 * 復用戰術模擬器驗證過的高清 PNG 匯出核心（含字體/圖片就緒等待與 iOS/Android pixelRatio 降級容錯）
 */
export async function exportCardToPng(
  element: HTMLElement,
  width: number,
  height: number
): Promise<string> {
  if (typeof document !== 'undefined' && document.fonts?.ready) {
    await document.fonts.ready;
  }

  const imgs = Array.from(element.querySelectorAll('img'));
  await Promise.all(
    imgs.map((img) => {
      if (img.complete) return Promise.resolve();
      return new Promise<void>((resolve) => {
        img.addEventListener('load', () => resolve(), { once: true });
        img.addEventListener('error', () => resolve(), { once: true });
      });
    })
  );

  const isMobile =
    typeof navigator !== 'undefined' && /iPhone|iPad|iPod|Android/i.test(navigator.userAgent);
  const ratios = isMobile ? [1.5, 1] : [2, 1.5, 1];
  let lastError: unknown;

  for (const pixelRatio of ratios) {
    try {
      return await toPng(element, {
        cacheBust: false,
        pixelRatio,
        width,
        height,
      });
    } catch (err) {
      lastError = err;
    }
  }
  throw lastError;
}

/**
 * 觸發 PNG 檔案下載（相容桌面與 iOS/Android 行動瀏覽器）
 */
export function downloadDataUrl(dataUrl: string, filename: string) {
  const link = document.createElement('a');
  link.download = filename;
  link.href = dataUrl;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
}
