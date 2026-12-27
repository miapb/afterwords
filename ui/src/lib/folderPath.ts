/** A path pasted from Explorer's "Copy as path" comes in double quotes. */
export function cleanFolder(text: string): string {
  return text.trim().replace(/^"(.*)"$/, '$1').trim()
}
