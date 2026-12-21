const $ = selector => document.querySelector(selector)
const html = value => String(value ?? '').replace(/[&<>"']/g, c =>
  ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]))
const url = encodeURIComponent
const sizes = s => s?.replace('x','×') ?? ''
const paths = {
  more:'M3 12a9 9 0 1 0 18 0 9 9 0 1 0-18 0M8 12h.2m3.8 0h.2m3.8 0h.2',
  add:'M12 5v14M5 12h14',
  split:'M3 4h18v16H3zM12 4v3m0 4v2m0 4v3',
  external:'M3 4h18v16H3zM3 16l6-6 5 5 3-3 4 4M16 8h.1',
  folder:'M3 5h7l2 2h9v12H3zm0 5h18',
  pin:'M12 22v-6m-6-1 2-5V5L6 3h12l-2 2v5l2 5z',
  sheet:'M4 3h16v18H4zM4 12h16M12 3v9M10 12v9M16 12v9',
  gallery:'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  filter:'M3 7h11m5 0h2M3 17h3m5 0h10M19 7a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0M11 17a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0',
  compare:'M12 2v20M8 5H3v14h5m8-14h5v14h-5', flow:'M8 16l3-3m2-2 3-3M8 18a3 3 0 1 1-6 0 3 3 0 0 1 6 0M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0M22 6a3 3 0 1 1-6 0 3 3 0 0 1 6 0',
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
  next:'M9 5l7 7-7 7', left:'M19 12H5m6-6-6 6 6 6', right:'M5 12h14m-6-6 6 6-6 6',
  download:'M5 16v4h14v-4M12 3v12m-5-5 5 5 5-5', open:'M13 4h7v7m0-7L9 15M9 5H4v15h15v-5', tick:'M4 12l5 5L20 6',
  cross:'M6 6l12 12M18 6 6 18', copy:'M9 9h11v12H9zM15 6V3H4v12h2',
  circle:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0', triangle:'M12 2 23 21H1Z',
  triangledown:'M12 22 23 3H1Z', diamond:'M12 1 23 12 12 23 1 12Z', square:'M3 3h18v18H3Z',
  plus:'M10 2h4v8h8v4h-8v8h-4v-8H2v-4h8Z', star:'M12 1l3 7 8 1-6 5 2 8-7-4-7 4 2-8-6-5 8-1Z',
  times:'M3 6l3-3 6 6 6-6 3 3-6 6 6 6-3 3-6-6-6 6-3-3 6-6Z', line:'M1 10h22v4H1Z'
}
function icon(key, color) {
  return `<svg aria-hidden="true" viewBox="0 0 24 24" stroke-linecap="round" stroke-linejoin="round"
    stroke="currentColor" stroke-width="${color ? 0 : 1.9}" fill="${color ? html(color) : 'none'}">
    <path d="${paths[key]}"/></svg>`
}

export { $, html, url, sizes, icon, paths }
