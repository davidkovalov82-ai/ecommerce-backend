import { useState, type FormEvent } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { useAuth } from '../auth/AuthContext';
import { AuthLayout } from '../components/AuthLayout';
import { Button } from '../components/Button';
import { Input, PasswordInput } from '../components/Input';
import { getErrorText } from '../utils/errors';
import { isValidEmail, sanitizeReturnTo } from '../utils/format';
import { usePageTitle } from '../hooks/usePageTitle';

const REGISTER_ASIDE_ITEMS = [
  { svgPath: '/images/shelf/turntable.svg', sizeClass: 'lg' as const },
  { svgPath: '/images/shelf/speaker.svg', sizeClass: 'xl' as const, delayClass: 'polka-delay-1' },
  { svgPath: '/images/shelf/headphones.svg', sizeClass: 'md' as const, delayClass: 'polka-delay-2' },
];

export function RegisterPage() {
  usePageTitle('Регистрация');
  const { registerAndLogin } = useAuth();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const returnTo = sanitizeReturnTo(searchParams.get('returnTo'));

  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [emailError, setEmailError] = useState('');
  const [formError, setFormError] = useState('');
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setFormError('');
    const badEmail = !isValidEmail(email);
    setEmailError(badEmail ? 'Введите адрес целиком, например name@example.com' : '');
    if (badEmail || password.length < 15) return;

    setSubmitting(true);
    try {
      await registerAndLogin(email.trim(), password);
      navigate(returnTo, { replace: true });
    } catch (err) {
      setFormError(getErrorText(err));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <AuthLayout
      tone="blue"
      asideTitle="Покупайте и продавайте с одного аккаунта"
      asideItems={REGISTER_ASIDE_ITEMS}
    >
      <h1 className="polka-h1">Новый аккаунт</h1>
      {formError ? (
        <div role="alert" className="polka-auth-error">
          {formError}
        </div>
      ) : null}
      <form className="polka-profile-section" onSubmit={(e) => void handleSubmit(e)} noValidate>
        <Input
          id="register-email"
          label="Email"
          type="email"
          autoComplete="email"
          value={email}
          error={emailError}
          onChange={(e) => {
            setEmail(e.target.value);
            if (emailError) setEmailError('');
          }}
        />
        <PasswordInput
          id="register-password"
          label="Придумайте пароль"
          autoComplete="new-password"
          value={password}
          showStrength
          onChange={(e) => setPassword(e.target.value)}
        />
        <Button type="submit" size="lg" fullWidth disabled={submitting || password.length < 15}>
          {submitting ? 'Создаём…' : 'Создать аккаунт'}
        </Button>
      </form>
      <p className="polka-auth-muted">
        Уже есть аккаунт?{' '}
        <Link to="/login" className="polka-auth-link">
          Войти
        </Link>
      </p>
    </AuthLayout>
  );
}
