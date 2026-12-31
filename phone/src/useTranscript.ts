import { useEffect, useState } from 'react'
import { speech, type Speech, type Transcript } from './speech.ts'

/** What is written of a recording so far. It is read again each time there is more. */
export function useTranscript(id: string, state: Speech | null): Transcript | null {
  const [transcript, setTranscript] = useState<Transcript | null>(null)
  const news = state?.writing === id ? state.progress : state?.written.includes(id)
  useEffect(() => {
    let over = false
    speech.transcript(id).then(
      (answer) => {
        if (!over) setTranscript(answer)
      },
      () => undefined,
    )
    return () => {
      over = true
    }
  }, [id, news])
  return transcript
}
