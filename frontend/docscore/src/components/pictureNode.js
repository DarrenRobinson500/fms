import { Node, mergeAttributes } from '@tiptap/core'
import { Plugin, PluginKey } from '@tiptap/pm/state'
import { isPictureSrc, pictureSource, picturesIn } from '../lib/pictures'

// Pictures in the editor (apps.docs.pictures), from blue's librarycore pictureNode: an inline node named 'image',
// so tiptap-markdown reads and writes it as ![what it shows](/api/docs/pictures/<key>/). Only the document's own
// pictures are kept: a picture from elsewhere (a web page's, or one Word pasted as a file:// address)
// isn't, as it couldn't be shown to every reader.
//
// A picture pasted (on its own: copying text from Word also puts a picture of it on the clipboard),
// dropped, or chosen with the toolbar's Picture button is stored with the document (pictureRef.current
// .upload) and put in the text: a paragraph of its own where the cursor is in an empty paragraph or
// at the end of one, after the paragraph otherwise (in a list or table: where the cursor is).
// pictureRef.current.onStatus({busy, error}) says how that went.

function insertPictures(editor, pictureRef, files, at = null) {
  const { upload, onStatus } = pictureRef.current
  if (!upload || !files.length) return
  onStatus?.({ busy: files.length === 1 ? 'Adding the picture…' : `Adding ${files.length} pictures…`, error: null })
  ;(async () => {
    let error = null
    for (const file of files) {
      try {
        const { url } = await upload(file)
        if (editor.isDestroyed) return
        const picture = { type: 'image', attrs: { src: url, alt: '' } }
        const { state } = editor
        const $at = state.doc.resolve(at ?? state.selection.from)
        const block = $at.parent
        if ($at.depth === 1 && block.isTextblock && block.content.size === 0) {
          editor.chain().focus().insertContentAt({ from: $at.before(), to: $at.after() },
            { type: 'paragraph', content: [picture] }).run()
        } else if ($at.depth === 1 && block.isTextblock) {
          editor.chain().focus().insertContentAt($at.after(), { type: 'paragraph', content: [picture] }).run()
        } else {
          editor.chain().focus().insertContentAt($at.pos, picture).run()
        }
        at = null
      } catch (err) {
        error = err.message
      }
    }
    onStatus?.({ busy: null, error })
  })()
}

export function createPictureExtension(pictureRef) {
  return Node.create({
    name: 'image',
    inline: true,
    group: 'inline',
    atom: true,
    draggable: true,
    selectable: true,

    addAttributes() {
      return { src: { default: null }, alt: { default: null }, title: { default: null } }
    },

    parseHTML() {
      return [{ tag: 'img[src]', getAttrs: el => (isPictureSrc(el.getAttribute('src')) ? null : false) }]
    },

    renderHTML({ HTMLAttributes }) {
      return ['img', mergeAttributes(HTMLAttributes)]
    },

    addNodeView() {
      return ({ node }) => {
        let current = node
        const dom = document.createElement('span')
        dom.className = 'doc-picture'
        const img = document.createElement('img')
        img.draggable = false
        dom.appendChild(img)
        const show = n => {
          const src = n.attrs.src
          img.alt = n.attrs.alt || ''
          img.title = n.attrs.alt || ''
          pictureSource(src).then(
            url => { if (current.attrs.src === src) { img.src = url; dom.classList.remove('doc-picture-missing') } },
            err => { if (current.attrs.src === src) { dom.classList.add('doc-picture-missing'); dom.dataset.error = err.message } },
          )
        }
        show(node)
        return {
          dom,
          update(n) {
            if (n.type !== current.type) return false
            const changed = n.attrs.src !== current.attrs.src || n.attrs.alt !== current.attrs.alt
            current = n
            if (changed) show(n)
            return true
          },
        }
      }
    },

    addCommands() {
      return {
        insertPictureFiles: files => ({ editor }) => {
          insertPictures(editor, pictureRef, Array.from(files || []))
          return true
        },
      }
    },

    addProseMirrorPlugins() {
      const editor = this.editor
      return [new Plugin({
        key: new PluginKey('pictures'),
        props: {
          handlePaste(view, event) {
            const files = picturesIn(event.clipboardData)
            if (!files.length || !pictureRef.current.upload || !view.editable) return false
            if ((event.clipboardData.getData('text/plain') || '').trim()) return false     // text, with a picture of it
            event.preventDefault()
            insertPictures(editor, pictureRef, files)
            return true
          },
          handleDrop(view, event) {
            const files = picturesIn(event.dataTransfer)
            if (!files.length || !pictureRef.current.upload || !view.editable) return false
            event.preventDefault()
            const at = view.posAtCoords({ left: event.clientX, top: event.clientY })
            insertPictures(editor, pictureRef, files, at ? at.pos : null)
            return true
          },
        },
      })]
    },
  })
}
