/* Copyright (c) 2026 Jinison. MIT licensed; see repository LICENSE.
 * Local subscription manager; community extension by Jinison.
 * Dashboard source: https://github.com/MetaCubeX/metacubexd (MIT).
 */
;(function () {
  if (window.__SUB_MGR_LOADED__) return
  if (!['127.0.0.1', 'localhost', '[::1]'].includes(location.hostname)) return
  window.__SUB_MGR_LOADED__ = true

  const zh = (document.documentElement.lang || navigator.language).startsWith(
    'zh',
  )
  const text = (en, cn) => (zh ? cn : en)
  const api = new URL('http://127.0.0.1:9099')
  const storageKey = 'metacubexd-subscriptions-token'
  let token = ''
  try {
    token = sessionStorage.getItem(storageKey) || ''
  } catch {
    // Storage can be disabled; the manager still works for this page session.
  }
  let revision = ''
  let busy = false

  const style = document.createElement('style')
  style.textContent = `
    #sm-fab{position:fixed;right:1.25rem;
      /* Sit below MetaCubeXD's page-specific back-to-top control on mobile. */
      bottom:calc(.75rem + env(safe-area-inset-bottom));z-index:80;padding:.65rem 1rem;
      border:1px solid var(--color-base-300,GrayText);border-radius:999px;
      color:var(--color-primary-content,HighlightText);background:var(--color-primary,Highlight);
      cursor:pointer;font:inherit}
    #sm-dialog{width:min(92vw,740px);max-height:88vh;border:1px solid var(--color-base-300,GrayText);
      border-radius:1rem;padding:1.4rem;background:var(--color-base-100,Canvas);
      color:var(--color-base-content,CanvasText);font:14px/1.6 system-ui,sans-serif}
    #sm-dialog::backdrop{background:rgb(0 0 0 / .45)}
    #sm-dialog h2{margin:0;font-size:1.1rem}#sm-dialog p{margin:.5rem 0 1rem}
    #sm-dialog button,#sm-dialog input{font:inherit;border:1px solid var(--color-base-300,GrayText);
      border-radius:.5rem;padding:.45rem .7rem;background:var(--color-base-200,Canvas);
      color:var(--color-base-content,CanvasText)}
    #sm-dialog button{cursor:pointer}#sm-dialog button:disabled{cursor:wait;opacity:.6}
    #sm-dialog :focus-visible,#sm-fab:focus-visible{outline:2px solid var(--color-primary,Highlight);outline-offset:2px}
    #sm-dialog input{min-width:0;width:100%}#sm-dialog label{display:grid;gap:.2rem}
    #sm-dialog .sm-settings,#sm-dialog .sm-form{display:grid;grid-template-columns:1fr auto;gap:.6rem;
      margin:.9rem 0}#sm-dialog .sm-row{display:flex;align-items:center;gap:.5rem;flex-wrap:wrap;
      border-bottom:1px solid var(--color-base-300,GrayText);padding:.7rem 0}
    #sm-dialog .sm-detail{flex:1;min-width:140px;overflow-wrap:anywhere}
    #sm-dialog .sm-detail small{display:block}#sm-dialog #sm-close{float:right}
    #sm-msg{min-height:1.6em;white-space:pre-wrap;overflow-wrap:anywhere}
    #sm-dialog .sm-danger{border-color:var(--color-error,GrayText)}
    @media(max-width:540px){#sm-dialog .sm-form,#sm-dialog .sm-settings{grid-template-columns:1fr}}
  `
  document.head.appendChild(style)

  const fab = document.createElement('button')
  fab.id = 'sm-fab'
  fab.type = 'button'
  fab.textContent = text('+ Subscriptions', '+ 订阅管理')
  fab.setAttribute('aria-haspopup', 'dialog')
  document.body.appendChild(fab)

  // Follow MetaCubeXD's page-specific back-to-top control when there is room.
  // On short mobile viewports the bottom nav leaves no vertical slot, so move
  // to the opposite bottom corner instead of intercepting the existing button.
  const positionFab = () => {
    const backToTop = document.querySelector('[data-testid="scroll-to-top"]')
    if (!backToTop || getComputedStyle(backToTop).visibility === 'hidden') {
      fab.style.top = ''
      fab.style.bottom = 'calc(5rem + env(safe-area-inset-bottom))'
      fab.style.left = ''
      fab.style.right = '1.25rem'
      return
    }
    const targetRect = backToTop.getBoundingClientRect()
    const fabRect = fab.getBoundingClientRect()
    const nav = document.querySelector(
      'nav[aria-label="Mobile bottom navigation"]',
    )
    const navTop = nav?.getBoundingClientRect().top ?? window.innerHeight
    const belowTop = targetRect.bottom + 8
    const hasVerticalSlot = belowTop + fabRect.height <= navTop - 8
    if (hasVerticalSlot) {
      fab.style.top = `${belowTop}px`
      fab.style.bottom = 'auto'
      fab.style.left = 'auto'
      fab.style.right = `${Math.max(16, window.innerWidth - targetRect.right)}px`
    } else {
      fab.style.top = 'auto'
      fab.style.bottom = `calc(${Math.max(16, window.innerHeight - navTop + 12)}px + env(safe-area-inset-bottom))`
      fab.style.left = '1.25rem'
      fab.style.right = 'auto'
    }
  }
  const fabObserver = new MutationObserver(positionFab)
  fabObserver.observe(document.body, { subtree: true, childList: true })
  window.addEventListener('resize', positionFab)
  document.addEventListener('scroll', positionFab, true)
  requestAnimationFrame(positionFab)

  const dialog = document.createElement('dialog')
  dialog.id = 'sm-dialog'
  dialog.setAttribute('aria-labelledby', 'sm-heading')
  dialog.innerHTML = `
    <button type="button" id="sm-close" aria-label="${text('Close', '关闭')}">×</button>
    <h2 id="sm-heading">${text('Subscription manager', '订阅管理')}</h2>
    <p>${text('Local companion required. URLs are masked. Adding a provider changes compatible proxy groups.', '需要本地管理后端；列表隐藏链接凭据。新增订阅会加入兼容的代理策略组。')}</p>
    <form class="sm-settings" id="sm-auth">
      <label>${text('Local management token (not the Mihomo secret)', '本地管理 Token（不是内核 Secret）')}
        <input id="sm-token" type="password" autocomplete="off" required>
      </label>
      <button type="submit">${text('Connect / refresh', '连接 / 刷新列表')}</button>
    </form>
    <div id="sm-list"></div>
    <form class="sm-form" id="sm-form">
      <label>${text('Subscription name', '订阅名称')}
        <input id="sm-name" maxlength="80" required autocomplete="off">
      </label>
      <label>${text('Subscription URL', '订阅链接')}
        <input id="sm-url" type="password" required autocomplete="off" spellcheck="false">
      </label>
      <button type="submit">${text('Add subscription', '添加订阅')}</button>
    </form>
    <p>${text('Saving can rewrite YAML formatting. Validation/reload failures roll back. Backups stay on this computer.', '保存可能重排 YAML 格式；校验或重载失败会回滚。备份仅保留在本机。')}</p>
    <div id="sm-msg" role="status" aria-live="polite"></div>
  `
  document.body.appendChild(dialog)
  const find = (id) => dialog.querySelector('#' + id)
  find('sm-token').value = token
  const show = (message) => {
    find('sm-msg').textContent = message
  }

  async function request(path, payload) {
    if (!token)
      throw new Error(
        text(
          'Enter the local management token first.',
          '请先填写本地管理 Token。',
        ),
      )
    const response = await fetch(new URL(path, api), {
      method: payload ? 'POST' : 'GET',
      headers: {
        Authorization: 'Bearer ' + token,
        ...(payload ? { 'Content-Type': 'application/json' } : {}),
      },
      ...(payload ? { body: JSON.stringify(payload) } : {}),
      cache: 'no-store',
      credentials: 'omit',
      signal: AbortSignal.timeout(180000),
    })
    const result = await response.json()
    if (!response.ok || !result.ok)
      throw new Error(result.msg || 'Request failed')
    return result
  }

  async function load() {
    revision = ''
    const result = await request('/api/list')
    revision = result.revision
    const list = find('sm-list')
    list.replaceChildren()
    if (!result.kernelOnline) {
      show(
        text(
          'Kernel is offline; node counts are unavailable.',
          '内核离线，无法获取节点数量。',
        ),
      )
    }
    if (!result.providers.length) {
      const empty = document.createElement('p')
      empty.textContent = text('No subscriptions yet.', '暂无订阅源。')
      list.appendChild(empty)
    }
    for (const provider of result.providers) {
      const row = document.createElement('div')
      row.className = 'sm-row'
      const detail = document.createElement('div')
      detail.className = 'sm-detail'
      const name = document.createElement('strong')
      name.textContent = provider.name
      const url = document.createElement('small')
      url.textContent = provider.url
      detail.append(name, url)
      const count = document.createElement('span')
      count.textContent = provider.count + text(' nodes', ' 节点')
      const refresh = document.createElement('button')
      refresh.type = 'button'
      refresh.textContent = text('Refresh', '刷新')
      refresh.onclick = () => act('/api/refresh', { name: provider.name })
      const remove = document.createElement('button')
      remove.type = 'button'
      remove.className = 'sm-danger'
      remove.textContent = text('Delete', '删除')
      remove.onclick = () => {
        if (
          confirm(
            text('Delete subscription ', '删除订阅 ') + provider.name + '?',
          )
        ) {
          act('/api/remove', { name: provider.name, revision })
        }
      }
      row.append(detail, count, refresh, remove)
      list.appendChild(row)
    }
  }

  async function act(path, payload) {
    if (busy) return
    busy = true
    const buttons = [...dialog.querySelectorAll('button')].filter(
      (button) => button.id !== 'sm-close',
    )
    buttons.forEach((button) => {
      button.disabled = true
    })
    show(text('Working; please wait...', '正在处理，请稍候……'))
    try {
      const result = await request(path, payload)
      if (path === '/api/add') find('sm-form').reset()
      await load()
      show(result.msg)
    } catch (error) {
      revision = ''
      show(
        error.message +
          text(' Refresh the list before retrying.', ' 请先刷新列表再重试。'),
      )
    } finally {
      busy = false
      dialog.querySelectorAll('button').forEach((button) => {
        button.disabled = false
      })
    }
  }

  fab.onclick = () => {
    dialog.showModal()
    if (token) load().catch((error) => show(error.message))
    else
      show(
        text(
          'Token is generated by the companion; see the fork README.',
          'Token 由本地后端生成，获取方式见仓库 README。',
        ),
      )
  }
  find('sm-close').onclick = () => dialog.close()
  dialog.addEventListener('close', () => fab.focus())
  find('sm-auth').onsubmit = async (event) => {
    event.preventDefault()
    if (busy) return
    token = find('sm-token').value.trim()
    try {
      sessionStorage.setItem(storageKey, token)
    } catch {
      // Deliberately keep only this page's in-memory token if storage is unavailable.
    }
    try {
      await load()
      show(text('Connected.', '已连接。'))
    } catch (error) {
      show(
        error.message +
          text(' Check the local companion service.', ' 请检查本地管理后端。'),
      )
    }
  }
  find('sm-form').onsubmit = (event) => {
    event.preventDefault()
    if (!revision) {
      show(text('Connect and refresh the list first.', '请先连接并刷新列表。'))
      return
    }
    act('/api/add', {
      name: find('sm-name').value.trim(),
      url: find('sm-url').value.trim(),
      revision,
    })
  }
})()
