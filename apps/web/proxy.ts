import { NextResponse, type NextRequest } from 'next/server';

// No public workspace auth yet. Reject alternate hosts and cross-origin browser writes.
export function proxy(request: NextRequest) {
  const host = request.headers.get('host') ?? '';
  const origin = request.headers.get('origin');
  const local = /^(127\.0\.0\.1|localhost|\[::1\])(?::\d{1,5})?$/i.test(host);
  const sameOrigin = !origin || origin === `http://${host}` || origin === `https://${host}`;
  if (!local || (!['GET', 'HEAD'].includes(request.method) && !sameOrigin)) {
    return NextResponse.json({ detail: 'Доступ к локальному API запрещён' }, { status: 403 });
  }
  return NextResponse.next();
}

export const config = { matcher: '/api/:path*' };
