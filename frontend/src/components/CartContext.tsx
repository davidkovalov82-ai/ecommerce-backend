import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useState,
  type ReactNode,
} from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useLocation, useNavigate } from 'react-router-dom';
import { fetchCart, removeCartItem, setCartItemQuantity } from '../api/cart';
import { useAuth } from '../auth/AuthContext';
import { useToast } from '../components/Toast';
import { getErrorText } from '../utils/errors';

interface CartContextValue {
  totalCount: number;
  quantities: Map<number, number>;
  bumpClass: string;
  isBusy: (productId: number) => boolean;
  addToCart: (productId: number, title: string, quantity?: number) => Promise<boolean>;
  toggleInCart: (productId: number, title: string) => Promise<void>;
}

const CartContext = createContext<CartContextValue | null>(null);

export function CartProvider({ children }: { children: ReactNode }) {
  const { isAuthenticated } = useAuth();
  const { showToast } = useToast();
  const navigate = useNavigate();
  const location = useLocation();
  const queryClient = useQueryClient();
  const [bumpCount, setBumpCount] = useState(0);
  const [pendingIds, setPendingIds] = useState<Set<number>>(new Set());

  const cartQuery = useQuery({
    queryKey: ['cart'],
    queryFn: fetchCart,
    enabled: isAuthenticated,
    staleTime: 15_000,
  });

  const quantities = useMemo(() => {
    const map = new Map<number, number>();
    for (const item of cartQuery.data?.items ?? []) {
      map.set(item.product_id, item.quantity);
    }
    return map;
  }, [cartQuery.data]);

  const totalCount = useMemo(() => {
    let total = 0;
    for (const qty of quantities.values()) {
      total += qty;
    }
    return total;
  }, [quantities]);

  const putMutation = useMutation({
    mutationFn: ({ productId, quantity }: { productId: number; quantity: number }) =>
      setCartItemQuantity(productId, quantity),
    onSuccess: (updated) => {
      queryClient.setQueryData(['cart'], updated);
      setBumpCount((n) => n + 1);
    },
  });

  const removeMutation = useMutation({
    mutationFn: (productId: number) => removeCartItem(productId),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['cart'] });
      setBumpCount((n) => n + 1);
    },
  });

  const markBusy = useCallback((productId: number, busy: boolean) => {
    setPendingIds((prev) => {
      const next = new Set(prev);
      if (busy) next.add(productId);
      else next.delete(productId);
      return next;
    });
  }, []);

  const redirectToLogin = useCallback(() => {
    const returnTo = `${location.pathname}${location.search}${location.hash}`;
    navigate(`/login?returnTo=${encodeURIComponent(returnTo)}`);
  }, [location.hash, location.pathname, location.search, navigate]);

  const addToCart = useCallback(
    async (productId: number, title: string, quantity = 1): Promise<boolean> => {
      if (!isAuthenticated) {
        redirectToLogin();
        return false;
      }
      markBusy(productId, true);
      try {
        await putMutation.mutateAsync({ productId, quantity });
        showToast(`Добавлено: ${title}`, { label: 'В корзину', to: '/cart' });
        return true;
      } catch (err) {
        showToast(getErrorText(err));
        return false;
      } finally {
        markBusy(productId, false);
      }
    },
    [isAuthenticated, markBusy, putMutation, redirectToLogin, showToast],
  );

  const toggleInCart = useCallback(
    async (productId: number, title: string): Promise<void> => {
      if (!isAuthenticated) {
        redirectToLogin();
        return;
      }
      const inCart = quantities.has(productId);
      markBusy(productId, true);
      try {
        if (inCart) {
          await removeMutation.mutateAsync(productId);
          showToast(`Убрано: ${title}`);
        } else {
          await putMutation.mutateAsync({ productId, quantity: 1 });
          showToast(`Добавлено: ${title}`, { label: 'В корзину', to: '/cart' });
        }
      } catch (err) {
        showToast(getErrorText(err));
      } finally {
        markBusy(productId, false);
      }
    },
    [
      isAuthenticated,
      markBusy,
      putMutation,
      quantities,
      redirectToLogin,
      removeMutation,
      showToast,
    ],
  );

  const isBusy = useCallback((productId: number) => pendingIds.has(productId), [pendingIds]);

  const value = useMemo<CartContextValue>(
    () => ({
      totalCount,
      quantities,
      bumpClass: bumpCount === 0 ? '' : bumpCount % 2 === 1 ? 'polka-bump-1' : 'polka-bump-0',
      isBusy,
      addToCart,
      toggleInCart,
    }),
    [totalCount, quantities, bumpCount, isBusy, addToCart, toggleInCart],
  );

  return <CartContext.Provider value={value}>{children}</CartContext.Provider>;
}

// eslint-disable-next-line react-refresh/only-export-components
export function useCart(): CartContextValue {
  const ctx = useContext(CartContext);
  if (!ctx) {
    throw new Error('useCart must be used inside CartProvider');
  }
  return ctx;
}
