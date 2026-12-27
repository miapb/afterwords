import { cleanFolder } from './folderPath'

it('takes the quotes off a path copied from Explorer', () => {
  expect(cleanFolder('  "C:\\Backups\\AfterWords"  ')).toBe('C:\\Backups\\AfterWords')
  expect(cleanFolder('C:\\Backups\\x')).toBe('C:\\Backups\\x')
})
