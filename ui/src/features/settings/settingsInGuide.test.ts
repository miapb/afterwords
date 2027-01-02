import { expect, it } from 'vitest'
import guide from '../../../../GUIDE.md?raw'
import { SETTINGS_GROUPS } from './settingsSections'

const PAGES = SETTINGS_GROUPS.flatMap((group) => group.items.map((item) => item.label))

it('has the pages in Settings under the same names in the guide', () => {
  const text = guide.replaceAll('**', '').replace(/\s+/g, ' ')
  const places = [...text.matchAll(/Settings > .{0,20}/g)].map(([place]) => place)
  expect(places).not.toHaveLength(0)
  expect(places.filter((place) => !PAGES.some((page) => place.startsWith(`Settings > ${page}`)))).toEqual([])
})
