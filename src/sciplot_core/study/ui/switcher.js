import { t } from './i18n.js'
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
  // A fast form submission can report a draft conflict before toggle is delivered.
  menu.onbeforetoggle = e => { if(e.newState==='open')alert.textContent='' }
  menu.ontoggle = async e => {
    if (e.newState!=='open') return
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
        const row=document.createElement('div')
        row.className='row'
        row.append(button)
        if (!same) {
          const remove=document.createElement('button')
          remove.title=t('从最近论文移除')
          remove.setAttribute('aria-label',remove.title)
          remove.innerHTML=icon('cross')
          remove.onclick=async()=>{
            try {
              await api('recent/remove',{path:item.path})
              row.remove()
            } catch(err) { alert.textContent=err.message }
          }
          row.append(remove)
        }
        $('#choices').append(row)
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
