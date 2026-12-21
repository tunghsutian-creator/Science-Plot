import { $, icon, html } from './common.js'

export function connectPapers(api,active,flush) {
  const menu = $('#recent'), alert = $('#recent [role=alert]')
  async function open(path) {
    alert.textContent = ''
    try {
      await flush()
      await api('switch',{path})
      menu.hidePopover()
    } catch (err) {
      alert.textContent = err.message
    }
  }
  menu.ontoggle = async e => {
    if (e.newState!=='open') return
    alert.textContent = ''
    $('#choices').replaceChildren()
    try {
      const {recent} = await api('recent')
      for (const item of recent) {
        const button = document.createElement('button')
        const same = item.path+'/Paper.sciplot'===active()
        const duplicate = recent.some(r=>r!==item && r.title===item.title)
        button.innerHTML = `<span>${html(duplicate ? item.path.split('/').pop() : item.title)}</span>
          ${same ? icon('tick') : ''}`
        button.title = item.path
        button.onclick = () => same ? menu.hidePopover() : open(item.path)
        $('#choices').append(button)
      }
    } catch (err) {
      alert.textContent = err.message
    }
  }
  $('#switch-paper').onsubmit = e => {
    e.preventDefault()
    open($('#folder').value.trim())
  }
}
