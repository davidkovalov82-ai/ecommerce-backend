import { useEffect, useRef, useState, type KeyboardEvent } from 'react';

export interface SelectOption<T extends string> {
  value: T;
  label: string;
}

export interface SelectProps<T extends string> {
  id: string;
  labelPrefix: string;
  value: T;
  options: readonly SelectOption<T>[];
  onChange: (value: T) => void;
  fullWidth?: boolean;
  invalid?: boolean;
  describedBy?: string;
}

export function Select<T extends string>({
  id,
  labelPrefix,
  value,
  options,
  onChange,
  fullWidth = false,
  invalid = false,
  describedBy,
}: SelectProps<T>) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);

  const currentIndex = Math.max(
    0,
    options.findIndex((o) => o.value === value),
  );
  const currentOption = options[currentIndex] ?? options[0];

  useEffect(() => {
    if (!open) return;
    const handlePointerDown = (event: PointerEvent) => {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener('pointerdown', handlePointerDown);
    return () => document.removeEventListener('pointerdown', handlePointerDown);
  }, [open]);

  const handleKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === 'Escape' && open) {
      event.preventDefault();
      setOpen(false);
      triggerRef.current?.focus();
      return;
    }
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
    event.preventDefault();
    if (!open) {
      setOpen(true);
      return;
    }
    const items = Array.from(
      rootRef.current?.querySelectorAll<HTMLButtonElement>('[role="option"]') ?? [],
    );
    if (items.length === 0) return;
    const activeIdx = items.indexOf(document.activeElement as HTMLButtonElement);
    const delta = event.key === 'ArrowDown' ? 1 : items.length - 1;
    const nextIdx = activeIdx < 0 ? currentIndex : (activeIdx + delta) % items.length;
    items[nextIdx]?.focus();
  };

  return (
    <div
      ref={rootRef}
      className={['polka-select', fullWidth ? 'polka-select-full' : '']
        .filter(Boolean)
        .join(' ')}
      onKeyDown={handleKeyDown}
    >
      <button
        ref={triggerRef}
        id={id}
        type="button"
        className={[
          'polka-select-trigger',
          fullWidth ? 'polka-select-trigger-full' : '',
          invalid ? 'polka-select-trigger-invalid' : '',
        ]
          .filter(Boolean)
          .join(' ')}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-invalid={invalid || undefined}
        aria-describedby={describedBy}
        aria-label={`${labelPrefix}: ${currentOption?.label ?? ''}`}
        onClick={() => setOpen((prev) => !prev)}
      >
        <span>{currentOption?.label}</span>
        <svg
          className={['polka-select-chev', open ? 'polka-select-chev-open' : '']
            .filter(Boolean)
            .join(' ')}
          width="14"
          height="9"
          viewBox="0 0 14 9"
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
        >
          <path d="M1 1.5l6 6 6-6" />
        </svg>
      </button>
      {open ? (
        <div className="polka-select-menu" role="listbox" aria-labelledby={id}>
          {options.map((opt) => {
            const selected = opt.value === value;
            return (
              <button
                key={opt.value}
                type="button"
                role="option"
                aria-selected={selected}
                className={[
                  'polka-select-option',
                  selected ? 'polka-select-option-active' : '',
                ]
                  .filter(Boolean)
                  .join(' ')}
                onClick={() => {
                  setOpen(false);
                  onChange(opt.value);
                  triggerRef.current?.focus();
                }}
              >
                <span>{opt.label}</span>
                {selected ? (
                  <svg
                    width="16"
                    height="12"
                    viewBox="0 0 16 12"
                    fill="none"
                    stroke="#0B7A43"
                    strokeWidth="2.4"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    aria-hidden="true"
                  >
                    <path d="M1.5 6l4.5 4.5 8.5-9" />
                  </svg>
                ) : null}
              </button>
            );
          })}
        </div>
      ) : null}
    </div>
  );
}
