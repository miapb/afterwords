import { execFileSync } from 'node:child_process'
import { readFileSync, rmSync, writeFileSync } from 'node:fs'
import { createServer as createProxy } from 'node:http'
import { createServer, type Server } from 'node:https'
import { connect, type AddressInfo } from 'node:net'
import { join } from 'node:path'
import { powershell } from './installed-app.ts'
import { INSTALLED, REPO } from './paths.ts'

/** Higher than any release, so the app wants it whatever its own version is. */
export const VERSION = '99.0.0'
const PASSWORD = 'throwaway'
const DOWNLOAD = '/miapb/afterwords/releases/download/test/setup.exe'

const signer = (...args: string[]) =>
  execFileSync(process.execPath, [join(REPO, 'packaging', 'signer', 'node_modules', '@tauri-apps', 'cli', 'tauri.js'), 'signer', ...args], { encoding: 'utf8' })

/** The key in the app that a release is signed with, as it stands in tauri.conf.json. */
function appKey() {
  const config = JSON.parse(readFileSync(join(REPO, 'ui', 'src-tauri', 'tauri.conf.json'), 'utf8')) as { plugins: { updater: { pubkey: string } } }
  return config.plugins.updater.pubkey
}

/** Whether the installed app takes the updates of the real releases, and not those of `offerUpdate`. */
export const trustsReleases = () => readFileSync(join(INSTALLED, 'afterwords.exe')).includes(appKey())

/**
 * Makes the installed app take `setup` as its next update. The app is a release and runs its own updater; what
 * is changed is only whom it trusts: its public key is replaced by a new one, and github.com, reached through the
 * proxy in `env`, is this server with a certificate made here.
 */
export async function offerUpdate(setup: string, folder: string) {
  const [key, pfx] = [join(folder, 'update.key'), join(folder, 'github.pfx')]
  const [exe, real] = [join(INSTALLED, 'afterwords.exe'), appKey()]
  let own = ''
  // The key's number is written without leading zeros, and the new key has to take the old one's place exactly.
  while (own.length !== real.length) {
    rmSync(key, { force: true })
    signer('generate', '--ci', '-f', '-p', PASSWORD, '-w', key)
    own = readFileSync(`${key}.pub`, 'utf8').trim()
  }
  const program = readFileSync(exe)
  const at = program.indexOf(real)
  if (at < 0) throw new Error('The installed app does not hold the key of tauri.conf.json')
  program.write(own, at, 'latin1')
  writeFileSync(exe, program)
  signer('sign', '-f', key, '-p', PASSWORD, '--app-version', VERSION, setup)
  const signature = readFileSync(`${setup}.sig`, 'utf8').trim()

  powershell(`$own = New-SelfSignedCertificate -DnsName 'github.com' -CertStoreLocation Cert:\\LocalMachine\\My
    Export-PfxCertificate -Cert $own -FilePath '${pfx}' -Password (ConvertTo-SecureString '${PASSWORD}' -AsPlainText -Force) | Out-Null
    Export-Certificate -Cert $own -FilePath '${pfx}.cer' | Out-Null
    Import-Certificate -FilePath '${pfx}.cer' -CertStoreLocation Cert:\\LocalMachine\\Root | Out-Null`)
  let downloads = 0
  const github = createServer({ pfx: readFileSync(pfx), passphrase: PASSWORD }, (request, response) => {
    if (request.url?.endsWith('/latest.json')) {
      const url = `https://github.com${DOWNLOAD}`
      response.end(JSON.stringify({ version: VERSION, notes: 'A test', pub_date: new Date().toISOString(), platforms: { 'windows-x86_64': { signature, url } } }))
    } else if (request.url === DOWNLOAD) {
      downloads++
      response.end(readFileSync(setup))
    } else response.writeHead(404).end()
  })
  const port = await listen(github)
  const proxy = createProxy().on('connect', (request, client, head) => {
    if (request.url !== 'github.com:443') return client.end('HTTP/1.1 403 Forbidden\r\n\r\n')
    const far = connect(port, '127.0.0.1', () => {
      client.write('HTTP/1.1 200 OK\r\n\r\n')
      far.write(head)
      far.pipe(client).pipe(far)
    })
    for (const end of [far, client]) end.on('error', () => (far.destroy(), client.destroy()))
  })
  const address = `http://127.0.0.1:${await listen(proxy as unknown as Server)}`
  return {
    get downloads() {
      return downloads
    },
    env: { HTTPS_PROXY: address, NO_PROXY: '127.0.0.1,localhost' },
    stop: () => {
      for (const server of [github, proxy]) {
        server.closeAllConnections()
        server.close()
      }
    },
  }
}

async function listen(server: Server) {
  await new Promise<void>((ready) => server.listen(0, '127.0.0.1', ready))
  return (server.address() as AddressInfo).port
}
