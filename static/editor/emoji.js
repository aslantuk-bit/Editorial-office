export const EMOJI_GROUPS = [
  {
    name: 'Лица',
    items: [
      '😀', '😃', '😄', '😁', '😆', '😅', '😂', '🤣', '😊', '😇',
      '🙂', '🙃', '😉', '😌', '😍', '😘', '😋', '😛', '😜', '🤪',
      '🤗', '🤔', '🤐', '😐', '😑', '😶', '😏', '😒', '🙄', '😬',
      '😴', '😷', '🤒', '🤕', '😎', '🤓', '😕', '😟', '😮', '😢',
      '😭', '😱', '😡'
    ]
  },
  {
    name: 'Жесты и люди',
    items: [
      '👍', '👎', '👌', '✌️', '🤞', '👏', '🙌', '🙏', '🤝', '💪',
      '👋', '✋', '👈', '👉', '👆', '👇', '☝️', '✍️', '👨‍💼', '👩‍💼',
      '👨‍⚖️', '👩‍⚖️', '👨‍💻', '👩‍💻', '👨‍🏫', '👩‍🔬', '🧑‍💻', '🧑‍⚖️', '👨‍👩‍👧‍👦', '👨‍👩‍👧',
      '👍🏽', '👋🏽'
    ]
  },
  {
    name: 'Символы',
    items: [
      '❤️', '🧡', '💛', '💚', '💙', '💜', '🖤', '💔', '✅', '❌',
      '⭕', '⚠️', '❗', '❓', '‼️', '✔️', '➕', '➖', '➡️', '⬅️',
      '⬆️', '⬇️', '🔴', '🟠', '🟡', '🟢', '🔵', '🟣', '⭐', '🌟',
      '✨', '💯', '🔥', '💡', '🔔', '🎉', '🎯', '♻️', '🆗', '🆕'
    ]
  },
  {
    name: 'Работа и право',
    items: [
      '⚖️', '📄', '📃', '📑', '📋', '📁', '📂', '🗂️', '📅', '📆',
      '📎', '📌', '📍', '🖊️', '✏️', '📝', '📚', '📖', '🔒', '🔓',
      '🔑', '🏛️', '🏢', '💼', '🖥️', '💻', '📱', '☎️', '📧', '📨',
      '📊', '📈', '📉', '💰', '💳', '🧾', '🔍', '🗓️'
    ]
  },
  {
    name: 'Природа',
    items: [
      '🌲', '🌳', '🌴', '🌵', '🌷', '🌹', '🌻', '🌼', '🍀', '🍁',
      '🌿', '☀️', '🌙', '🌈', '☁️', '⛅', '🌧️', '⛈️', '❄️', '🌊',
      '💧', '🐶', '🐱', '🐭', '🐴', '🦊', '🐻', '🐼', '🐯', '🦁',
      '🐸', '🐵', '🐔', '🦅', '🐝', '🦋'
    ]
  },
  {
    name: 'Еда',
    items: [
      '🍎', '🍐', '🍊', '🍋', '🍌', '🍉', '🍇', '🍓', '🍒', '🍑',
      '🍍', '🥝', '🍅', '🥕', '🌽', '🥔', '🍞', '🧀', '🥚', '🍳',
      '🥞', '🍔', '🍕', '🌭', '🍟', '🍣', '🍜', '🍝', '🍰', '🍪',
      '☕', '🍵', '🍺', '🍷'
    ]
  },
  {
    name: 'Флаги',
    items: [
      '🇰🇿', '🇷🇺', '🇺🇸', '🇪🇺', '🇺🇳', '🇬🇧', '🇩🇪', '🇫🇷', '🇨🇳', '🇯🇵',
      '🇺🇦', '🇧🇾', '🇹🇷', '🇮🇹', '🇪🇸', '🇰🇬', '🇺🇿', '🏁', '🚩'
    ]
  }
];

const RECENT_KEY = 'editorial.emoji.recent';
const RECENT_LIMIT = 24;
const choices = new Set(EMOJI_GROUPS.flatMap(({ items }) => items));

export function recentEmoji() {
  try {
    const stored = JSON.parse(localStorage.getItem(RECENT_KEY));
    return Array.isArray(stored)
      ? [...new Set(stored.filter((item) => choices.has(item)))].slice(0, RECENT_LIMIT)
      : [];
  } catch {
    return [];
  }
}

export function pushRecent(emoji) {
  if (!choices.has(emoji)) return;
  try {
    const recent = [emoji, ...recentEmoji().filter((item) => item !== emoji)].slice(0, RECENT_LIMIT);
    localStorage.setItem(RECENT_KEY, JSON.stringify(recent));
  } catch {
    // The picker can still insert emoji when storage is unavailable.
  }
}
