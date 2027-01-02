import { useState, type InputHTMLAttributes } from 'react';
import { passwordMeterClass } from '../utils/format';

export interface InputProps extends InputHTMLAttributes<HTMLInputElement> {
  id: string;
  label: string;
  error?: string;
}

export function Input({ id, label, error, className, readOnly, ...rest }: InputProps) {
  const errorId = error ? `${id}-error` : undefined;
  return (
    <div className="polka-field">
      <label className="polka-label" htmlFor={id}>
        {label}
      </label>
      <input
        id={id}
        readOnly={readOnly}
        aria-invalid={error ? 'true' : undefined}
        aria-describedby={errorId}
        className={['polka-input', readOnly ? 'polka-input-readonly' : '', className ?? '']
          .filter(Boolean)
          .join(' ')}
        {...rest}
      />
      {error ? (
        <div id={errorId} role="alert" className="polka-field-error">
          {error}
        </div>
      ) : null}
    </div>
  );
}

export interface PasswordInputProps extends Omit<InputHTMLAttributes<HTMLInputElement>, 'type'> {
  id: string;
  label: string;
  error?: string;
  showStrength?: boolean;
  showToggle?: boolean;
  visible?: boolean;
  onToggleVisible?: () => void;
}

export function PasswordInput({
  id,
  label,
  error,
  showStrength = false,
  showToggle = true,
  visible: controlledVisible,
  onToggleVisible,
  value,
  ...rest
}: PasswordInputProps) {
  const [internalVisible, setInternalVisible] = useState(false);
  const visible = controlledVisible ?? internalVisible;
  const toggle = onToggleVisible ?? (() => setInternalVisible((v) => !v));
  const len = typeof value === 'string' ? value.length : 0;
  const enough = len >= 15;
  const errorId = error ? `${id}-error` : undefined;
  const hintId = showStrength ? `${id}-hint` : undefined;

  return (
    <div className="polka-field">
      <label className="polka-label" htmlFor={id}>
        {label}
      </label>
      <div className="polka-input-wrap">
        <input
          id={id}
          type={visible ? 'text' : 'password'}
          value={value}
          aria-invalid={error ? 'true' : undefined}
          aria-describedby={[errorId, hintId].filter(Boolean).join(' ') || undefined}
          className={['polka-input', showToggle ? 'polka-input-pw' : ''].filter(Boolean).join(' ')}
          {...rest}
        />
        {showToggle ? (
          <button type="button" className="polka-pw-toggle" onClick={toggle}>
            {visible ? 'Скрыть' : 'Показать'}
          </button>
        ) : null}
      </div>
      {showStrength ? (
        <>
          <div className="polka-pw-meter" aria-hidden="true">
            <div
              className={[
                'polka-pw-meter-fill',
                passwordMeterClass(len),
                enough ? 'polka-pw-meter-fill-ok' : '',
              ]
                .filter(Boolean)
                .join(' ')}
            />
          </div>
          <div
            id={hintId}
            className={['polka-pw-hint', enough ? 'polka-pw-hint-ok' : ''].filter(Boolean).join(' ')}
          >
            {enough
              ? 'Длины хватает'
              : len > 0
                ? `Нужно ещё ${15 - len}`
                : 'Минимум 15 символов, подойдёт фраза из нескольких слов'}
          </div>
        </>
      ) : null}
      {error ? (
        <div id={errorId} role="alert" className="polka-field-error">
          {error}
        </div>
      ) : null}
    </div>
  );
}
