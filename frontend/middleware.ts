import { NextRequest, NextResponse } from 'next/server';

const ALLOWED_ADMIN_HOSTS = new Set([
  'admin.tpbl-advstats.com',
  'localhost',
  '127.0.0.1',
]);

export function middleware(req: NextRequest) {
  const rawHost = req.headers.get('x-forwarded-host') || req.headers.get('host') || '';
  const hostname = rawHost.split(',')[0].trim().split(':')[0].toLowerCase();

  if (!ALLOWED_ADMIN_HOSTS.has(hostname)) {
    return NextResponse.redirect(new URL('/', req.url));
  }

  return NextResponse.next();
}

export const config = {
  matcher: ['/system-console', '/system-console/:path*'],
};
