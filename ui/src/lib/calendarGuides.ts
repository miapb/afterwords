export interface CalendarGuide {
  name: string
  steps: string[]
  /** What people should know before they make the link. */
  warning?: string
  note?: string
}

/** Where each calendar has its private link, in the words of its own buttons. */
export const CALENDAR_GUIDES: CalendarGuide[] = [
  {
    name: 'Google Calendar',
    steps: [
      'Open calendar.google.com on your PC and go to Settings.',
      'Under Settings for my calendars, choose your calendar, then Integrate calendar.',
      'Copy the link under Secret address in iCal format.',
    ],
    note: 'If that link is not there, your employer has turned it off.',
  },
  {
    name: 'Outlook',
    steps: [
      'Open the calendar on outlook.com or outlook.office.com, then Settings, Calendar and Shared calendars.',
      'Under Publish a calendar, choose your calendar and Can view all details. With less, the titles are missing.',
      'Choose Publish and copy the ICS link.',
    ],
    note: 'If you cannot publish a calendar, your employer has turned it off.',
  },
  {
    name: 'iCloud',
    warning: 'This makes the calendar public: anyone who has the link can read all of it. Turn Public Calendar off again if you disconnect.',
    steps: [
      'Open icloud.com/calendar and choose the info button beside your calendar.',
      'Turn on Public Calendar and copy the link.',
    ],
  },
  {
    name: 'Nextcloud',
    steps: ['In Calendar, open the sharing of your calendar and add a share link.', "In that link's menu, choose Copy subscription link."],
  },
  {
    name: 'Other calendars',
    steps: ['Look for a link called iCal, ICS or subscription. It starts with https:// or webcal://.'],
  },
]
