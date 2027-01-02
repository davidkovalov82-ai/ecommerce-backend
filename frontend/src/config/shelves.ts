export type CollectionSlug = 'home' | 'sound' | 'travel';

export interface ShelfSlot {
  title: string;
  svgPath: string;
  widthClass: string;
  glow?: boolean;
  delayClass: string;
}

export interface CollectionConfig {
  slug: CollectionSlug;
  title: string;
  bannerClass: string;
  edgeClass: string;
  relatedCategoryName: string;
  relatedHeading: string;
  slots: readonly ShelfSlot[];
}

export const SHELF_COLLECTIONS: readonly CollectionConfig[] = [
  {
    slug: 'home',
    title: 'Для дома',
    bannerClass: 'polka-shelf-home',
    edgeClass: 'polka-shelf-edge-home',
    relatedCategoryName: 'Кухня',
    relatedHeading: 'Ещё для дома',
    slots: [
      {
        title: 'Настольная лампа с абажуром',
        svgPath: '/images/shelf/lamp.svg',
        widthClass: 'polka-stand-w-lamp',
        glow: true,
        delayClass: '',
      },
      {
        title: 'Стул с деревянными ножками',
        svgPath: '/images/shelf/chair.svg',
        widthClass: 'polka-stand-w-chair',
        delayClass: 'polka-delay-1',
      },
      {
        title: 'Фикус в горшке',
        svgPath: '/images/shelf/plant.svg',
        widthClass: 'polka-stand-w-plant',
        delayClass: 'polka-delay-2',
      },
      {
        title: 'Набор из четырёх книг',
        svgPath: '/images/shelf/books.svg',
        widthClass: 'polka-stand-w-books',
        delayClass: 'polka-delay-3',
      },
    ],
  },
  {
    slug: 'sound',
    title: 'Звук',
    bannerClass: 'polka-shelf-sound',
    edgeClass: 'polka-shelf-edge-sound',
    relatedCategoryName: 'Электроника',
    relatedHeading: 'С этим смотрят',
    slots: [
      {
        title: 'Беспроводные наушники',
        svgPath: '/images/shelf/headphones.svg',
        widthClass: 'polka-stand-w-headphones',
        delayClass: '',
      },
      {
        title: 'Проигрыватель пластинок',
        svgPath: '/images/shelf/turntable.svg',
        widthClass: 'polka-stand-w-turntable',
        delayClass: 'polka-delay-1',
      },
      {
        title: 'Полочная колонка',
        svgPath: '/images/shelf/speaker.svg',
        widthClass: 'polka-stand-w-speaker',
        delayClass: 'polka-delay-2',
      },
      {
        title: 'Радиоприёмник с антенной',
        svgPath: '/images/shelf/radio.svg',
        widthClass: 'polka-stand-w-radio',
        delayClass: 'polka-delay-3',
      },
    ],
  },
  {
    slug: 'travel',
    title: 'В дорогу',
    bannerClass: 'polka-shelf-travel',
    edgeClass: 'polka-shelf-edge-travel',
    relatedCategoryName: 'Спорт',
    relatedHeading: 'С этим смотрят',
    slots: [
      {
        title: 'Чемодан для ручной клади',
        svgPath: '/images/shelf/suitcase.svg',
        widthClass: 'polka-stand-w-suitcase',
        delayClass: '',
      },
      {
        title: 'Городской рюкзак, 22 литра',
        svgPath: '/images/shelf/backpack.svg',
        widthClass: 'polka-stand-w-backpack',
        delayClass: 'polka-delay-1',
      },
      {
        title: 'Кроссовки для бега',
        svgPath: '/images/shelf/sneaker.svg',
        widthClass: 'polka-stand-w-sneaker',
        delayClass: 'polka-delay-2',
      },
      {
        title: 'Бутылка для воды, 700 мл',
        svgPath: '/images/shelf/bottle.svg',
        widthClass: 'polka-stand-w-bottle',
        delayClass: 'polka-delay-3',
      },
    ],
  },
];

export function getCollectionBySlug(slug: string | undefined): CollectionConfig | undefined {
  return SHELF_COLLECTIONS.find((c) => c.slug === slug);
}
