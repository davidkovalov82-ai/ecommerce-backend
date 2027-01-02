import { useAuth } from '../auth/AuthContext';
import { ButtonLink } from '../components/Button';
import { useCart } from '../components/CartContext';

export function CartPlaceholderPage() {
  const { isAuthenticated } = useAuth();
  const { totalCount } = useCart();

  return (
    <section className="polka-empty-banner">
      <div className="polka-empty-inner">
        <h1 className="polka-empty-title">Корзина скоро появится</h1>
        <p className="polka-empty-text">
          {isAuthenticated
            ? `Полноценная корзина и оформление заказа появятся в следующем шаге. Сейчас в вашей корзине товаров: ${totalCount}.`
            : 'Корзина появится в следующем шаге. Пока можно выбирать товары и добавлять их в корзину после входа.'}
        </p>
        <div className="polka-shelf-tabs">
          <ButtonLink to="/catalog" variant="dark" size="lg">
            Перейти в каталог
          </ButtonLink>
          <ButtonLink to="/" variant="white" size="lg">
            На главную
          </ButtonLink>
        </div>
      </div>
      <div className="polka-empty-art" aria-hidden="true">
        <span className="polka-drop">
          <img src="/images/shelf/kettle.svg" alt="" className="polka-empty-art-img" />
        </span>
      </div>
      <div className="polka-empty-ledge" />
      <div className="polka-empty-edge" />
      <div className="polka-empty-base" />
    </section>
  );
}

export function ComingSoonPage({ title }: { title: string }) {
  return (
    <section className="polka-empty-banner">
      <div className="polka-empty-inner">
        <h1 className="polka-empty-title">{title}</h1>
        <p className="polka-empty-text">
          Этот раздел появится в одном из следующих шагов.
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
          <img src="/images/shelf/books.svg" alt="" className="polka-empty-art-img" />
        </span>
      </div>
      <div className="polka-empty-ledge" />
      <div className="polka-empty-edge" />
      <div className="polka-empty-base" />
    </section>
  );
}
