export type ToneOption = { id: string; label: string }

/**
 * Scelta del tono: un vero radiogroup (fieldset + legend + input radio),
 * non chip cliccabili senza stato.
 */
export function ToneSelector({
  options,
  value,
  onChange,
  legend = 'Tono',
  name = 'tone',
}: {
  options: ToneOption[]
  value: string
  onChange: (id: string) => void
  legend?: string
  name?: string
}) {
  return (
    <fieldset className="space-y-1">
      <legend className="text-sm text-mc-text-2">{legend}</legend>
      <div className="flex flex-wrap gap-2">
        {options.map((option) => (
          <label
            key={option.id}
            className={`chip cursor-pointer ${value === option.id ? 'border-mc-brand bg-[var(--mc-info-bg)] text-mc-text' : ''}`}
          >
            <input
              type="radio"
              name={name}
              value={option.id}
              checked={value === option.id}
              onChange={() => onChange(option.id)}
              className="h-4 w-4 accent-[var(--mc-brand)]"
            />
            {option.label}
          </label>
        ))}
      </div>
    </fieldset>
  )
}
