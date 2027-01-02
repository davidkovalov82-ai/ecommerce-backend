import { usePageTitle } from '../hooks/usePageTitle';

export function HelpPage() {
  usePageTitle('Помощь');
  return (
    <>
      <h1 className="polka-h1">Помощь</h1>
      <div className="polka-help-section">
        <div className="polka-help-grid">
          <section className="polka-help-card polka-help-blue">
            <h2 className="polka-h2-sub">Как оплатить</h2>
            <p>
              Картой на защищённой странице Stripe. Данные карты мы не видим и не храним.
            </p>
            <p>
              Пока заказ ждёт оплаты, товары закреплены за вами. Если не оплатить вовремя, заказ закроется, а товары вернутся в продажу.
            </p>
          </section>
          <section className="polka-help-card polka-help-peach">
            <h2 className="polka-h2-sub">Как отменить заказ и вернуть деньги</h2>
            <p>
              Пока ничего не отправлено, откройте заказ и нажмите «Отменить заказ». Вся сумма вернётся на ту же карту.
            </p>
            <p>
              Если хотя бы одна посылка уже в пути, отменить заказ нельзя.
            </p>
          </section>
          <section className="polka-help-card polka-help-yellow">
            <h2 className="polka-h2-sub">Как приходит заказ</h2>
            <p>
              Товары разных продавцов приезжают отдельными посылками. Каждую видно в заказе.
            </p>
            <p>
              Получили посылку? Подтвердите это в заказе.
            </p>
          </section>
          <section className="polka-help-card polka-help-green">
            <h2 className="polka-h2-sub">Как продавать</h2>
            <p>
              Отдельный аккаунт не нужен. Добавьте товар в разделе «Мои товары», укажите цену и остаток.
            </p>
            <p>
              Когда товар купят, адрес появится в разделе «Отправления».
            </p>
          </section>
        </div>
      </div>
    </>
  );
}
