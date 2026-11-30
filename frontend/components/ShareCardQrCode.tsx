'use client';

import React, { useEffect, useState } from 'react';
import QRCode from 'qrcode';

interface ShareCardQrCodeProps {
  url: string;
  size?: number;
}

export default function ShareCardQrCode({ url, size = 52 }: ShareCardQrCodeProps) {
  const [dataUrl, setDataUrl] = useState<string>('');

  useEffect(() => {
    let active = true;
    if (!url) return;
    QRCode.toDataURL(url, {
      width: 160,
      margin: 1,
      errorCorrectionLevel: 'M',
      color: {
        dark: '#0E1117',
        light: '#FFFFFF',
      },
    })
      .then((res) => {
        if (active) setDataUrl(res);
      })
      .catch(() => {
        if (active) setDataUrl('');
      });
    return () => {
      active = false;
    };
  }, [url]);

  if (!dataUrl) {
    return (
      <div
        style={{ width: size, height: size }}
        className="rounded-lg bg-white/10 border border-white/20 shrink-0"
      />
    );
  }

  return (
    <div className="flex flex-col items-center shrink-0">
      <img
        src={dataUrl}
        alt="直達頁面 QR Code"
        width={size}
        height={size}
        style={{ width: size, height: size }}
        className="rounded-lg bg-white p-0.5 border border-white/20 shadow-md block"
      />
    </div>
  );
}
