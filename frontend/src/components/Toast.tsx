import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { Link } from 'react-router-dom';

export interface ToastAction {
  label: string;
  to?: string;
  onClick?: () => void;
}

interface ToastState {
  message: string;
  action?: ToastAction;
}

interface ToastContextValue {
  showToast: (
    message: string,
    action?: ToastAction,
    options?: { durationMs?: number },
  ) => void;
  dismissToast: () => void;
}

const ToastContext = createContext<ToastContextValue | null>(null);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toast, setToast] = useState<ToastState | null>(null);
  const timerRef = useRef<number | null>(null);

  const dismissToast = useCallback(() => {
    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current);
      timerRef.current = null;
    }
    setToast(null);
  }, []);

  const showToast = useCallback(
    (
      message: string,
      action?: ToastAction,
      options?: { durationMs?: number },
    ) => {
      if (timerRef.current !== null) {
        window.clearTimeout(timerRef.current);
      }
      setToast({ message, action });
      const duration = options?.durationMs ?? 2600;
      timerRef.current = window.setTimeout(() => {
        setToast(null);
        timerRef.current = null;
      }, duration);
    },
    [],
  );

  useEffect(
    () => () => {
      if (timerRef.current !== null) {
        window.clearTimeout(timerRef.current);
      }
    },
    [],
  );

  const value = useMemo<ToastContextValue>(
    () => ({ showToast, dismissToast }),
    [showToast, dismissToast],
  );

  return (
    <ToastContext.Provider value={value}>
      {children}
      <div className="polka-toast-wrap" aria-live="polite">
        {toast ? (
          <div className="polka-toast" role="status">
            <span>{toast.message}</span>
            {toast.action?.to ? (
              <Link
                className="polka-toast-action"
                to={toast.action.to}
                onClick={dismissToast}
              >
                {toast.action.label}
              </Link>
            ) : toast.action?.onClick ? (
              <button
                type="button"
                className="polka-toast-action polka-toast-action-btn"
                onClick={() => {
                  const fn = toast.action?.onClick;
                  dismissToast();
                  fn?.();
                }}
              >
                {toast.action.label}
              </button>
            ) : null}
          </div>
        ) : null}
      </div>
    </ToastContext.Provider>
  );
}

// eslint-disable-next-line react-refresh/only-export-components
export function useToast(): ToastContextValue {
  const ctx = useContext(ToastContext);
  if (!ctx) {
    throw new Error('useToast must be used inside ToastProvider');
  }
  return ctx;
}
