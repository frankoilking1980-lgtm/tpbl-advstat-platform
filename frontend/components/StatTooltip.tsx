'use client';

import React, { useEffect, useRef, useState } from 'react';
import { getStatGlossaryEntry } from '@/lib/statGlossary';

interface StatTooltipProps {
  statKey: string;
  children: React.ReactNode;
  /** 若包在可點擊排序的 <th> 內，設為 true 以免點擊文字時阻擋表頭排序；手機端可點擊右側微標圖示展開說明 */
  insideSortableHeader?: boolean;
  align?: 'center' | 'left' | 'right';
  placement?: 'bottom' | 'top';
  className?: string;
}

export default function StatTooltip({
  statKey,
  children,
  insideSortableHeader = false,
  align = 'center',
  placement = 'bottom',
  className = '',
}: StatTooltipProps) {
  const entry = getStatGlossaryEntry(statKey);
  const [open, setOpen] = useState(false);
  const wrapperRef = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    if (!open) return;
    const handleOutside = (e: MouseEvent | TouchEvent) => {
      if (wrapperRef.current && !wrapperRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener('mousedown', handleOutside);
    document.addEventListener('touchstart', handleOutside);
    const placementPosClass =
    placement === 'top' ? 'bottom-full mb-2' : 'top-full mt-2';

  return () => {
      document.removeEventListener('mousedown', handleOutside);
      document.removeEventListener('touchstart', handleOutside);
    };
  }, [open]);

  if (!entry) {
    return <span className={className}>{children}</span>;
  }

  const alignPosClass =
    align === 'right'
      ? 'right-0'
      : align === 'left'
      ? 'left-0'
      : 'left-1/2 -translate-x-1/2';

  const placementPosClass =
    placement === 'top' ? 'bottom-full mb-2' : 'top-full mt-2';

  return (
    <span
      ref={wrapperRef}
      className={`relative inline-flex items-center gap-1 ${className}`}
      onMouseEnter={() => setOpen(true)}
      onMouseLeave={() => setOpen(false)}
    >
      {insideSortableHeader ? (
        <>
          <span className="border-b border-dotted border-gray-500/70 group-hover:border-amber-400/80 transition-colors">
            {children}
          </span>
          <button
            type="button"
            aria-label={`${entry.key} ${entry.label} 說明`}
            onClick={(e) => {
              e.stopPropagation();
              setOpen((prev) => !prev);
            }}
            className="inline-flex items-center justify-center w-3.5 h-3.5 rounded-full text-[9px] font-bold bg-white/10 text-gray-300 hover:bg-amber-500/25 hover:text-amber-300 transition-colors shrink-0"
          >
            ?
          </button>
        </>
      ) : (
        <span
          role="button"
          tabIndex={0}
          aria-label={`${entry.key} ${entry.label} 說明`}
          onClick={(e) => {
            e.stopPropagation();
            setOpen((prev) => !prev);
          }}
          onKeyDown={(e) => {
            if (e.key === 'Enter' || e.key === ' ') {
              e.preventDefault();
              e.stopPropagation();
              setOpen((prev) => !prev);
            }
          }}
          className="border-b border-dotted border-gray-500/70 hover:border-amber-400 cursor-help transition-colors"
        >
          {children}
        </span>
      )}

      {open && (
        <span
          role="tooltip"
          onClick={(e) => e.stopPropagation()}
          className={`absolute ${placementPosClass} ${alignPosClass} z-50 w-56 sm:w-64 p-2.5 rounded-xl bg-[#0D1117]/95 backdrop-blur-md border border-amber-500/40 shadow-2xl text-left font-sans font-normal normal-case tracking-normal whitespace-normal pointer-events-auto`}
        >
          <span className="block text-[11px] font-bold text-amber-400 mb-0.5">
            {entry.key}・{entry.label}
          </span>
          <span className="block text-xs text-gray-200 leading-relaxed">
            {entry.plainText}
          </span>
        </span>
      )}
    </span>
  );
}
