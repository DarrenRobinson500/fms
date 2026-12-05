import { useEffect } from 'react'

// The browser tab's title while a page is shown (index.html's otherwise), put back when it goes.
export default function useTitle(title) {
  useEffect(() => {
    const before = document.title
    document.title = title
    return () => { document.title = before }
  }, [title])
}
