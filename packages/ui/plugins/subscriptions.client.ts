// Community fork extension; kept separate from upstream's optional control agent.
export default defineNuxtPlugin((nuxtApp) => {
  nuxtApp.hook('app:mounted', () => {
    if (document.querySelector('script[data-local-subscriptions]')) return
    const script = document.createElement('script')
    script.src = 'submgr.js'
    script.dataset.localSubscriptions = 'true'
    document.body.appendChild(script)
  })
})
