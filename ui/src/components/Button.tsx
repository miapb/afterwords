import type { ButtonHTMLAttributes, Ref } from 'react'
import { cx } from '../lib/cx'
import styles from './Button.module.css'
import { Icon } from './Icon'

type Variant = 'primary' | 'secondary' | 'ghost' | 'accent' | 'danger' | 'dangerText'

interface Props extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: Variant
  size?: 'sm' | 'md'
  /** Shown instead of the text, which becomes the tooltip and the name. */
  icon?: 'edit' | 'trash'
  ref?: Ref<HTMLButtonElement>
}

export function Button({ variant = 'secondary', size = 'md', icon, className, children, type, ...rest }: Props) {
  const text = icon && typeof children === 'string' ? children : undefined
  return (
    <button
      type={type === 'submit' ? 'submit' : 'button'}
      className={cx(styles.button, styles[variant], size === 'sm' && styles.sm, icon && styles.icon, 'press', className)}
      title={text}
      aria-label={text}
      {...rest}
    >
      {icon ? <Icon name={icon} size={16} /> : children}
    </button>
  )
}
