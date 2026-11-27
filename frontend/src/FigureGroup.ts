import { Node } from '@tiptap/react'
import type { DOMOutputSpec } from '@tiptap/pm/model'

type Panel = { src: string; alt: string; caption: string; sourceBlock: string | null }

export const FigureGroup = Node.create({
  name: 'figureGroup',
  group: 'block',
  atom: true,
  selectable: true,
  draggable: true,

  addAttributes() {
    return {
      panels: { default: [], rendered: false },
      caption: { default: '', rendered: false },
    }
  },

  parseHTML() {
    return [{
      tag: 'figure.exercise-figure-group',
      getAttrs(element) {
        const panels = Array.from(element.querySelectorAll(':scope > .exercise-figure-items > figure.exercise-figure'))
          .flatMap(panel => {
            const image = panel.querySelector('img[src]')
            const src = image?.getAttribute('src')
            return src ? [{
              src, alt: image?.getAttribute('alt') ?? '', caption: panel.querySelector('figcaption')?.textContent ?? '',
              sourceBlock: panel.getAttribute('data-source-block'),
            }] : []
          })
        return panels.length ? { panels, caption: element.querySelector(':scope > figcaption')?.textContent ?? '' } : false
      },
    }]
  },

  renderHTML({ node }) {
    const items = (node.attrs.panels as Panel[]).map(({ src, alt, caption, sourceBlock }): DOMOutputSpec => [
      'figure', { class: 'exercise-figure', ...(sourceBlock ? { 'data-source-block': sourceBlock } : {}) },
      ['img', { src, alt }],
      ['figcaption', caption],
    ])
    return [
      'figure', { class: 'exercise-figure-group' }, ['div', { class: 'exercise-figure-items' }, ...items],
      ...(node.attrs.caption ? [['figcaption', node.attrs.caption] as DOMOutputSpec] : []),
    ]
  },
})
