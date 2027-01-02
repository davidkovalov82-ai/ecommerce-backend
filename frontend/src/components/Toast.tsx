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
  open: boolean;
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
  const hideTimerRef = useRef<number | null>(null);
  const unmountTimerRef = useRef<number | null>(null);
  const enterFrameRef = useRef<number | null>(null);

  const clearTimers = useCallback(() => {
    if (hideTimerRef.current !== null) {
      window.clearTimeout(hideTimerRef.current);
      hideTimerRef.current = null;
    }
    if (unmountTimerRef.current !== null) {
      window.clearTimeout(unmountTimerRef.current);
      unmountTimerRef.current = null;
    }
    if (enterFrameRef.current !== null) {
      window.cancelAnimationFrame(enterFrameRef.current);
      enterFrameRef.current = null;
    }
  }, []);

  const dismissToast = useCallback(() => {
    clearTimers();
    setToast((prev) => (prev ? { ...prev, open: false } : null));
    unmountTimerRef.current = window.setTimeout(() => {
      setToast(null);
      unmountTimerRef.current = null;
    }, 300);
  }, [clearTimers]);

  const showToast = useCallback(
    (
      message: string,
      action?: ToastAction,
      options?: { durationMs?: number },
    ) => {
      clearTimers();
      setToast({ message, action, open: false });
      enterFrameRef.current = window.requestAnimationFrame(() => {
        setToast((prev) => (prev ? { ...prev, open: true } : null));
        enterFrameRef.current = null;
      });
      const duration = options?.durationMs ?? 2400;
      hideTimerRef.current = window.setTimeout(() => {
        setToast((prev) => (prev ? { ...prev, open: false } : null));
        hideTimerRef.current = null;
        unmountTimerRef.current = window.setTimeout(() => {
          setToast(null);
          unmountTimerRef.current = null;
        }, 300);
      }, duration);
    },
    [clearTimers],
  );

  useEffect(() => clearTimers, [clearTimers]);

  const value = useMemo<ToastContextValue>(
    () => ({ showToast, dismissToast }),
    [showToast, dismissToast],
  );

  return (
    <ToastContext.Provider value={value}>
      {children}
      <div className="polka-toast-wrap" aria-live="polite">
        {toast ? (
          <div
            className={['polka-toast', toast.open ? 'polka-toast-on' : '']
              .filter(Boolean)
              .join(' ')}
            role="status"
          >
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
