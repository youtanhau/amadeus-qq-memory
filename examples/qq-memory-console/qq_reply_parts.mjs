const targetLength = 420
const minPartLength = 130
const minTailLength = 90
const maxParts = 4

export function replyParts(text, { breakAfter } = {}) {
  let parts = [text]
  if (Array.isArray(breakAfter) && breakAfter.length && breakAfter.length < maxParts) {
    const lines = text.split('\n')
    const ends = [...breakAfter, lines.length]
    if (ends.every((end, i) => Number.isInteger(end) && end > (ends[i - 1] ?? 0))) {
      const marked = ends.map((end, i) => lines.slice(ends[i - 1] ?? 0, end).join('\n'))
      if (marked.every(part => part.trim())) parts = marked
    }
  }
  let remainingBreaks = maxParts - parts.length
  return parts.flatMap(part => {
    const chunks = splitLongText(part, remainingBreaks + 1)
    remainingBreaks -= chunks.length - 1
    return chunks
  })
}

function splitLongText(text, limit) {
  if (text.length <= targetLength || limit <= 1) return [text]

  const paragraphs = [], sentences = []
  let offset = 0, fence = '', afterParagraph = false
  for (const line of text.split('\n')) {
    const marker = line.match(/^ {0,3}(`{3,}|~{3,})/)
    if (marker) {
      if (!fence) fence = marker[1]
      else if (marker[1].startsWith(fence) && !line.slice(marker[0].length).trim()) fence = ''
      afterParagraph = !fence
    } else if (!fence) {
      if (line.trim()) {
        afterParagraph = true
        // Leave Markdown lines and lines containing literal links or code intact.
        if (!/^(?: {4}|\t|\s*(?:[#>|*+]|-\s|\d+[.)]\s))/.test(line) && !/https?:\/\/|\x60|\]\(|\|/.test(line)) {
          for (const stop of line.matchAll(/(?:[。！？]+|[.!?]+(?=\s|$))[”’」』）】"']*/g)) {
            sentences.push(offset + stop.index + stop[0].length)
          }
        }
      } else if (afterParagraph) {
        paragraphs.push(offset)
        afterParagraph = false
      }
    }
    offset += line.length + 1
  }

  const parts = []
  let start = 0
  while (parts.length < limit - 1 && text.length - start > targetLength) {
    const usable = position => position >= start + minPartLength && position <= text.length - minTailLength
    const nearby = position => usable(position) && position <= start + targetLength
    const boundary = paragraphs.findLast(nearby) ?? sentences.findLast(nearby)
      ?? paragraphs.find(usable) ?? sentences.find(usable)
    if (boundary === undefined) break
    parts.push(text.slice(start, boundary).trimEnd())
    const gap = text.slice(boundary).match(/^(?:[ \t\r]*\n)+|^[ \t]+/)
    start = boundary + (gap?.[0].length ?? 0)
  }
  return [...parts, text.slice(start)]
}
