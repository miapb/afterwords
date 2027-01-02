import type { EngineStatus } from '../api/types'
import { isLinux } from './system'

/** The desktop window opens only the hosts in src-tauri/src/pages.rs. */
export interface Page {
  label: string
  url: string
}

export interface GuideChoice {
  /** A setting's name, as the service's own page shows it, or the plan someone has. */
  setting: string
  choose: string
  why?: string
  page?: Page
}

export interface GuideStep {
  text: string
  /** The page the step is done on. */
  page?: Page
  /** What to pick for each setting on that page, or what to do for each plan. */
  choices?: readonly GuideChoice[]
}

export interface Guide {
  title: string
  steps: readonly GuideStep[]
  note?: string
}

export interface Service {
  name: string
  url: string
  /** What sets it apart, for someone choosing between the services. */
  about: string
  guide: Guide
}

const KEY_TITLE = 'How to get a key, step by step'
const PASTE: GuideStep = { text: 'Copy the key at once, since it is shown only this one time. Paste it below and choose Save key.' }

// The steps and names of buttons were checked against each service's own help pages in December 2026.
export const CLAUDE_GUIDE: Guide = {
  title: KEY_TITLE,
  steps: [
    {
      text: 'Sign in to the Claude Console, or make an account. Summaries are paid for with credit there, also when you have a Claude subscription.',
      page: { label: 'Open the Claude Console', url: 'https://platform.claude.com/' },
    },
    {
      text: 'Get credit. How depends on your Claude subscription:',
      choices: [
        {
          setting: 'Max or Ultra',
          choose: 'Use the monthly API credits in your plan',
          why: 'On claude.ai, under Billing, find API credits and link your Console organization. You can do it once you have had the plan for 7 days.',
          page: { label: 'Open Billing on claude.ai', url: 'https://claude.ai/settings/billing' },
        },
        {
          setting: 'Team',
          choose: 'Ask an owner of the team',
          why: 'The plan has monthly API credits too, and an owner links them for everyone.',
        },
        {
          setting: 'Any other, or none',
          choose: 'Buy credits, from 5 US dollars',
          why: 'Free, Pro and Enterprise have no API credits in the plan.',
          page: { label: 'Open Billing in the Console', url: 'https://platform.claude.com/spending/billing' },
        },
      ],
    },
    {
      text: 'Set a monthly spend limit, so that a mistake or a lost key can never cost more than that.',
      page: { label: 'Open Spend limits', url: 'https://platform.claude.com/spending/spend-limits' },
    },
    {
      text: 'Make a personal API key, not an Admin key. Choose Create key, and Somewhere else if you are asked where you will use it. Then fill in:',
      page: { label: 'Open API keys', url: 'https://platform.claude.com/keys/api-keys' },
      choices: [
        { setting: 'Name', choose: 'AfterWords' },
        {
          setting: 'Expires',
          choose: 'Never, or a date',
          why: 'It cannot be changed later. After the date you need a new key.',
        },
        {
          setting: 'Linked account',
          choose: 'Your own name, marked (you)',
          why: 'Not a service account, and not Not linked, which is an old kind of key.',
        },
        {
          setting: 'Scope',
          choose: 'A workspace, such as the default one',
          why: 'Not Organization: AfterWords cannot use such a key.',
        },
      ],
    },
    PASTE,
  ],
}

const OLLAMA_TITLE = 'How to set up Ollama, step by step'
const OLLAMA_NOTE =
  'The model runs on your own PC, so the speed depends on it. Without a good graphics card a summary can take many minutes.'

const OLLAMA_WINDOWS: Guide = {
  title: OLLAMA_TITLE,
  steps: [
    {
      text: 'Download Ollama and install it. It is free and needs no account.',
      page: { label: 'Open the download page', url: 'https://ollama.com/download/windows' },
    },
    {
      text: 'Open Ollama, choose the model qwen3:14b in the list next to the message field, and send it any message. That downloads the model, about 9 GB.',
    },
    { text: 'Leave Ollama running, come back here and choose Check again. Then pick the model below.' },
  ],
  note: OLLAMA_NOTE,
}

/** Ollama has no window of its own on Linux: it is used from a terminal. */
const OLLAMA_LINUX: Guide = {
  title: OLLAMA_TITLE,
  steps: [
    {
      text: 'Install Ollama with the command on its download page, in a terminal. It is free and needs no account.',
      page: { label: 'Open the download page', url: 'https://ollama.com/download/linux' },
    },
    { text: 'In the terminal, run: ollama pull qwen3:14b' },
    {
      text: 'When the model is downloaded, about 9 GB, come back here and choose Check again. Then pick the model below. If Ollama is not running, start it with: ollama serve',
    },
  ],
  note: OLLAMA_NOTE,
}

export const ollamaGuide = (): Guide => (isLinux() ? OLLAMA_LINUX : OLLAMA_WINDOWS)

export const SERVICES: readonly Service[] = [
  {
    name: 'OpenAI',
    url: 'https://api.openai.com/v1',
    about: 'The company behind ChatGPT.',
    guide: {
      title: KEY_TITLE,
      steps: [
        {
          text: 'Sign in to the OpenAI Platform, or make an account. A ChatGPT subscription, such as Plus or Pro, does not pay for use with a key.',
          page: { label: 'Open the OpenAI Platform', url: 'https://platform.openai.com/' },
        },
        {
          text: 'Add credit under Billing. The smallest amount is 5 US dollars.',
          page: { label: 'Open Billing', url: 'https://platform.openai.com/settings/organization/billing' },
        },
        {
          text: 'Choose Create new secret key. Then fill in:',
          page: { label: 'Open API keys', url: 'https://platform.openai.com/api-keys' },
          choices: [
            { setting: 'Owned by', choose: 'You', why: 'Not a service account.' },
            { setting: 'Name', choose: 'AfterWords' },
            { setting: 'Project', choose: 'The default project, or one of your own' },
            {
              setting: 'Permissions',
              choose: 'All',
              why: 'Read Only cannot write summaries.',
            },
          ],
        },
        PASTE,
      ],
      note: "To cap what it can cost, set a monthly budget under Limits in the project's settings there.",
    },
  },
  {
    name: 'OpenRouter',
    url: 'https://openrouter.ai/api/v1',
    about: 'One account for models from many companies. The text goes through OpenRouter to the company behind the model you pick.',
    guide: {
      title: KEY_TITLE,
      steps: [
        {
          text: 'Sign in to OpenRouter, or make an account, and add credit.',
          page: { label: 'Open Credits', url: 'https://openrouter.ai/settings/credits' },
        },
        {
          text: 'Make an ordinary API key, not a management key. Choose Create, then fill in:',
          page: { label: 'Open Keys', url: 'https://openrouter.ai/settings/keys' },
          choices: [
            { setting: 'Name', choose: 'AfterWords' },
            { setting: 'Owner', choose: 'Me' },
            { setting: 'Expiration', choose: 'No expiration, or a date', why: 'After the date you need a new key.' },
            {
              setting: 'Credit limit',
              choose: 'An amount that resets each month',
              why: 'A lost key can never cost more than that.',
            },
          ],
        },
        PASTE,
      ],
    },
  },
  {
    name: 'Groq',
    url: 'https://api.groq.com/openai/v1',
    about: 'Fast answers from open models. The free plan is enough for short meetings only.',
    guide: {
      title: KEY_TITLE,
      steps: [
        {
          text: 'Sign in to the Groq Console, or make an account.',
          page: { label: 'Open the Groq Console', url: 'https://console.groq.com/' },
        },
        {
          text: 'For longer meetings, add a card under Billing. The free plan refuses texts that are over its limit per minute.',
          page: { label: 'Open Billing', url: 'https://console.groq.com/settings/billing' },
        },
        {
          text: 'Choose Create API Key, then fill in:',
          page: { label: 'Open API keys', url: 'https://console.groq.com/keys' },
          choices: [
            { setting: 'Display Name', choose: 'AfterWords' },
            { setting: 'Expiration', choose: 'No expiration, or a date', why: 'After the date you need a new key.' },
          ],
        },
        PASTE,
      ],
    },
  },
  {
    name: 'Mistral',
    url: 'https://api.mistral.ai/v1',
    about: 'A European company.',
    guide: {
      title: KEY_TITLE,
      steps: [
        {
          text: 'Sign in to Mistral, or make an account. Buy credits and turn on pay as you go: the free mode does not include use from other apps.',
          page: { label: 'Open Subscription', url: 'https://admin.mistral.ai/subscription' },
        },
        {
          text: 'Set a spending limit with Add limit, so that a lost key can never cost more than that.',
          page: { label: 'Open Spending limits', url: 'https://admin.mistral.ai/organization/spending-limits' },
        },
        {
          text: 'Choose New key, then fill in:',
          page: { label: 'Open API keys', url: 'https://console.mistral.ai/api-keys' },
          choices: [
            { setting: 'Name', choose: 'AfterWords' },
            {
              setting: 'Expiration',
              choose: 'None, or a date',
              why: 'It cannot be changed later. After the date you need a new key.',
            },
            {
              setting: 'Connector access',
              choose: 'Shared connectors only',
              why: 'AfterWords uses no connectors.',
            },
          ],
        },
        PASTE,
      ],
    },
  },
  {
    name: 'LM Studio',
    url: 'http://localhost:1234/v1',
    about: 'Runs on this PC, so nothing is sent anywhere. Free, and needs no key.',
    guide: {
      title: 'How to set up LM Studio, step by step',
      steps: [
        {
          text: 'Download LM Studio and install it. It is free.',
          page: { label: 'Open LM Studio', url: 'https://lmstudio.ai/' },
        },
        { text: 'In LM Studio, search for a model and download it. LM Studio says which ones suit your PC.' },
        { text: 'In LM Studio, open the Developer tab and turn on Start server.' },
        { text: 'Come back here and choose Check again. Then pick the model below.' },
      ],
    },
  },
]

export function findService(status: EngineStatus): Service | undefined {
  return SERVICES.find((s) => s.url === status.base_url)
}

// Checked against the service's own pages in January 2027.
export const SONIOX_GUIDE: Guide = {
  title: KEY_TITLE,
  steps: [
    {
      text: 'Sign in to the Soniox Console, or make an account. What you use is paid for there.',
      page: { label: 'Open the Soniox Console', url: 'https://console.soniox.com/' },
    },
    { text: 'Open your project and go to API keys. Choose Create API key, give it the name AfterWords, and turn on Full access.' },
    PASTE,
  ],
}
