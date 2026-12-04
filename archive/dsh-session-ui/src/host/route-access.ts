import type { IncomingMessage } from 'node:http'

export const protectedRoute = { kind: 'exact', auth: 'required' } as const

export interface RoutePeer {
  readonly principal: { readonly kind: string }
}

/** alpha.3 的 WebServer 传入已认证的访问者。rc.5 将同一请求交给 Connection 校验。 */
export function requestRejection(connection: unknown, req: IncomingMessage, peer?: RoutePeer): 401 | 403 | undefined {
  if (peer !== undefined) return peer.principal.kind === 'owner' ? undefined : 403
  const legacy = connection as { requestRejection?(req: IncomingMessage): 401 | 403 | undefined } | undefined
  return typeof legacy?.requestRejection === 'function' ? legacy.requestRejection(req) : 401
}

export function isSameOrigin(req: IncomingMessage): boolean {
  const raw = req.headers['sec-fetch-site']
  const value = Array.isArray(raw) ? raw[0] : raw
  return value === undefined || value === '' || value === 'same-origin' || value === 'none'
}
