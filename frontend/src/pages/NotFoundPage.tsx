import { ButtonLink } from '../components/Button';
import { usePageTitle } from '../hooks/usePageTitle';

export function NotFoundPage() {
  usePageTitle('Страница не найдена');
  return (
    <section className="polka-empty-banner">
      <div className="polka-empty-inner">
        <h1 className="polka-empty-title">Эта полка пуста</h1>
        <p className="polka-empty-text">
          Такой страницы нет. Возможно, товар сняли с продажи или в ссылке ошибка.
        </p>
        <div className="polka-shelf-tabs">
          <ButtonLink to="/" variant="dark" size="lg">
            На главную
          </ButtonLink>
          <ButtonLink to="/catalog" variant="white" size="lg">
            Все товары
          </ButtonLink>
        </div>
      </div>
      <div className="polka-empty-art" aria-hidden="true">
        <span className="polka-drop">
          <img src="/images/shelf/mug.svg" alt="" className="polka-empty-art-img" />
        </span>
      </div>
      <div className="polka-empty-ledge" />
      <div className="polka-empty-edge" />
      <div className="polka-empty-base" />
    </section>
  );
}
