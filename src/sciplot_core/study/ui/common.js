const $ = selector => document.querySelector(selector)
const html = value => String(value ?? '').replace(/[&<>"']/g, c =>
  ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]))
const url = encodeURIComponent
const sizes = s => s?.replace('x','×') ?? ''
const paths = {
  more:'M3 12a9 9 0 1 0 18 0 9 9 0 1 0-18 0M8 12h.2m3.8 0h.2m3.8 0h.2',
  undo:'M9 5 3 11l6 6M3 11h11a6 6 0 0 1 6 6v2',
  add:'M12 5v14M5 12h14',
  split:'M3 4h18v16H3zM12 4v3m0 4v2m0 4v3',
  external:'M3 4h18v16H3zM3 16l6-6 5 5 3-3 4 4M16 8h.1',
  trash:'M4 6h16M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7',
  send:'M12 20V4m-6 6 6-6 6 6',
  pin:'M12 22v-6m-6-1 2-5V5L6 3h12l-2 2v5l2 5z',
  sheet:'M4 3h16v18H4zM4 12h16M12 3v9M10 12v9M16 12v9',
  gallery:'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  filter:'M3 7h11m5 0h2M3 17h3m5 0h10M19 7a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0M11 17a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0',
  compare:'M12 2v20M8 5H3v14h5m8-14h5v14h-5',
  moon:'M21 14A9 9 0 0 1 10 3a9 9 0 1 0 11 11Z',
  sun:'M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1 1m12 12 1 1M5 19l1-1M18 6l1-1',
  layers:'M2 7l10-5 10 5-10 5zM2 12l10 5 10-5M2 17l10 5 10-5',
  note:'M21 11.5a9 8.5 0 0 1-12 8L4 21l1.4-4A9 8.5 0 1 1 21 11.5Z',
  search:'M17.5 10.5a7 7 0 1 1-14 0 7 7 0 1 1 14 0M16 16l5 5',
  history:'M3 11a9 9 0 1 1 2 7M3 5v6h6m3-4v6l3 2',
  prev:'M15 5l-7 7 7 7', down:'M5 9l7 7 7-7', up:'M5 15l7-7 7 7',
  slide:'M10 8l-4 4 4 4m4-8 4 4-4 4',
  lock:'M6 10h12v11H6z M8 10V7a4 4 0 0 1 8 0v3 M12 15v2',
  unlock:'M6 10h12v11H6z M8 10V7a4 4 0 0 1 8 0 M12 15v2',
  next:'M9 5l7 7-7 7', right:'M5 12h14m-6-6 6 6-6 6',
  tick:'M4 12l5 5L20 6',
  cross:'M6 6l12 12M18 6 6 18'
}
function icon(key) {
  return `<svg aria-hidden="true" viewBox="0 0 24 24" stroke-linecap="round" stroke-linejoin="round"
    stroke="currentColor" stroke-width="1.9" fill="none">
    <path d="${paths[key]}"/></svg>`
}
export { $, html, url, sizes, icon }
