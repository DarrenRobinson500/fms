// Opening another of the FMS's apps in a new tab: on its own so tests can see where it would go.
//
// The tab is opened at once, while the click still counts (a tab opened after waiting for the server is
// stopped as a pop-up), and sent on, or closed, once the server has answered. Meanwhile it can say what it
// is waiting for (say()).
export function openTab() {
  const tab = window.open('', '_blank')
  return {
    say: (text) => {
      try {
        if (!tab || tab.closed) return
        tab.document.title = 'FMS'
        tab.document.body.style.font = '14px system-ui, sans-serif'
        tab.document.body.style.margin = '2rem'
        tab.document.body.textContent = text
      } catch { /* the browser keeps the tab to itself: it just stays blank */ }
    },
    go: (url) => {
      if (tab && !tab.closed) tab.location.href = url
      else window.open(url, '_blank')   // the browser refused the early tab: try now
    },
    close: () => tab?.close(),
  }
}
