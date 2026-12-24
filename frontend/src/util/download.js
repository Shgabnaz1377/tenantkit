/** Save ``data`` as a pretty-printed JSON file named ``name``. */
export function downloadJson(data, name) {
  downloadBlob(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }), name)
}

/** Save a Blob (e.g. from `api.get(path, { blob: true })`) as a file named ``name``. */
export function downloadBlob(blob, name) {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = name
  document.body.append(link)
  link.click()
  link.remove()
  // Some browsers start the download after click() returns.
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

/** Today's date where the user is, as YYYY-MM-DD (toISOString() would give UTC's). */
export function today(now = new Date()) {
  const pad = (n) => String(n).padStart(2, '0')
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`
}
