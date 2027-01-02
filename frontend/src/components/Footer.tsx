import { Link } from 'react-router-dom';

export function Footer() {
  return (
    <footer className="polka-footer">
      <Link to="/seller/products">Продавать на Полке</Link>
      <Link to="/help">Оплата и возврат</Link>
      <Link to="/help">Помощь</Link>
    </footer>
  );
}
