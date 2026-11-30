'use client';

import React, { useEffect, useRef, useState } from 'react';
import { Check, Link2 } from 'lucide-react';

interface CopyDeepLinkButtonProps {
  getUrl: () => string;
  label?: string;
  className?: string;
}

export default function CopyDeepLinkButton({
  getUrl,
  label = '複製直達網址',
  className = '',
}: CopyDeepLinkButtonProps) {
  const [copied, setCopied] = useState(false);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    return () => {
      if (timerRef.current) clearTimeout(timerRef.current);
    };
  }, []);

  const handleCopy = async () => {
    const url = getUrl();
    if (!url) return;
    try {
      await navigator.clipboard.writeText(url);
    } catch {
      const textarea = document.createElement('textarea');
      textarea.value = url;
      textarea.style.position = 'fixed';
      textarea.style.opacity = '0';
      document.body.appendChild(textarea);
      textarea.select();
      document.execCommand('copy');
      document.body.removeChild(textarea);
    }
    setCopied(true);
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = setTimeout(() => setCopied(false), 2000);
  };

  return (
    <button
      type="button"
      onClick={handleCopy}
      className={`inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border text-xs font-medium transition-colors shrink-0 ${
        copied
          ? 'bg-emerald-500/15 border-emerald-500/40 text-emerald-300'
          : 'bg-[#0E1117] hover:bg-[#1C2128] border-[#30363D] text-gray-300 hover:text-white'
      } ${className}`}
    >
      {copied ? (
        <>
          <Check className="w-3.5 h-3.5 text-emerald-400" />
          <span>已複製連結</span>
        </>
      ) : (
        <>
          <Link2 className="w-3.5 h-3.5 text-[#FF9100]" />
          <span>{label}</span>
        </>
      )}
    </button>
  );
}
