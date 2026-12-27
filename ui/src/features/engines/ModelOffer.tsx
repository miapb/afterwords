import { useId, useState } from 'react'
import { errorText } from '../../api/errors'
import { useEngines, useSettings, useUpdateEngine } from '../../api/queries'
import type { EnginePatch } from '../../api/types'
import { Button } from '../../components/Button'
import { findEngine } from '../../lib/engines'
import { cx } from '../../lib/cx'
import card from '../updates/UpdateReady.module.css'
import styles from './ModelOffer.module.css'

/**
 * In the side menu when Claude writes the summaries with a model that has a newer one. Nothing changes
 * until the person says yes, and a no is kept: that model is not offered again.
 */
export function ModelOffer() {
  const settings = useSettings()
  const engines = useEngines()
  const update = useUpdateEngine('claude_api')
  const titleId = useId()
  const [message, setMessage] = useState('')
  const offer =
    settings.data?.default_engine === 'claude_api' ? findEngine(engines.data, 'claude_api')?.offer : null

  const answer = (patch: EnginePatch, done: string) => {
    if (!update.isPending) update.mutate(patch, { onSuccess: () => setMessage(done) })
  }

  return (
    <>
      {offer && (
        <section className={card.card} aria-labelledby={titleId}>
          <p id={titleId} className={card.title}>
            Claude {offer.name} is available
          </p>
          <p className={cx(card.text, styles.text)}>
            It can write your summaries instead of {offer.current_name}, at the same price per token.
          </p>
          <div className={card.actions}>
            <Button
              size="sm"
              aria-disabled={update.isPending}
              onClick={() => answer({ model: offer.model }, `Claude ${offer.name} writes your summaries now.`)}
            >
              Switch
            </Button>
            <Button
              size="sm"
              variant="ghost"
              aria-disabled={update.isPending}
              onClick={() => answer({ declined_model: offer.model }, `Claude ${offer.current_name} is kept.`)}
            >
              Keep {offer.current_name}
            </Button>
          </div>
          {update.isError && (
            <p className={card.text} role="alert">
              Not saved: {errorText(update.error)}
            </p>
          )}
        </section>
      )}
      <p className="visually-hidden" role="status">
        {message}
      </p>
    </>
  )
}
