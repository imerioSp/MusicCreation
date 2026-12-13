import { forwardRef } from 'react'

export type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'danger'

export type ButtonProps = React.ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: ButtonVariant
  /** Mostra lo spinner, disabilita il click e annuncia "Invio…". */
  loading?: boolean
  loadingLabel?: string
}

const VARIANT_CLASS: Record<ButtonVariant, string> = {
  primary: 'btn',
  secondary: 'btn-secondary',
  ghost: 'btn-ghost',
  danger: 'btn-danger',
}

/** Bottone base: stati default, hover, focus-visible, active, disabled e loading. */
export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { variant = 'primary', loading = false, loadingLabel = 'Invio…', className = '', children, disabled, ...rest },
  ref,
) {
  return (
    <button
      ref={ref}
      className={`${VARIANT_CLASS[variant]} ${className}`}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      {...rest}
    >
      {loading && <span className="spinner" aria-hidden="true" />}
      {loading ? loadingLabel : children}
    </button>
  )
})

export type IconButtonProps = Omit<React.ButtonHTMLAttributes<HTMLButtonElement>, 'aria-label'> & {
  /** Nome accessibile obbligatorio: il bottone contiene solo un'icona. */
  label: string
  variant?: ButtonVariant
}

/** Bottone solo icona: il nome accessibile è obbligatorio per costruzione. */
export const IconButton = forwardRef<HTMLButtonElement, IconButtonProps>(function IconButton(
  { label, variant = 'secondary', className = '', children, ...rest },
  ref,
) {
  return (
    <button
      ref={ref}
      type="button"
      aria-label={label}
      title={label}
      className={`${VARIANT_CLASS[variant]} btn-icon ${className}`}
      {...rest}
    >
      <span aria-hidden="true">{children}</span>
    </button>
  )
})
