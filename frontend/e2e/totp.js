import { createHmac } from 'node:crypto'

/** RFC 6238 code for a base32 secret, as an authenticator app would show it. */
export function totp(secret, offset = 0) {
  const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'
  let bits = ''
  for (const char of secret.replace(/\s|=/g, '').toUpperCase()) {
    bits += alphabet.indexOf(char).toString(2).padStart(5, '0')
  }
  const key = Buffer.from(bits.match(/.{8}/g).map((byte) => parseInt(byte, 2)))
  const counter = Buffer.alloc(8)
  counter.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30000) + offset))
  const digest = createHmac('sha1', key).update(counter).digest()
  const start = digest[digest.length - 1] & 0x0f
  const number = digest.readUInt32BE(start) & 0x7fffffff
  return String(number % 1_000_000).padStart(6, '0')
}

/**
 * Like totp(), but first waits out the end of a 30-second step if fewer than
 * `margin` ms are left. Otherwise the server can receive the code in the next
 * step, where a code from one step back (offset -1) is two steps old and refused.
 */
export async function freshTotp(secret, offset = 0, margin = 4000) {
  const left = 30000 - (Date.now() % 30000)
  if (left < margin) await new Promise((resolve) => setTimeout(resolve, left + 250))
  return totp(secret, offset)
}
