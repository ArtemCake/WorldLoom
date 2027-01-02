// frontend/src/js/features/catalog/dm-tools.js

// Бросок кубиков для мастера: выражения вида «2d6+3», «d20», «1d8-1».
// История последних бросков живёт в DOM и не уходит на сервер.

const initializedRoots = new WeakSet();

const DICE_PATTERN = /^(\d*)d(\d+)([+-]\d+)?$/i;
const MAX_HISTORY = 20;

function parseExpression(raw) {
    const match = DICE_PATTERN.exec(raw.trim().toLowerCase());
    if (!match) return null;

    const count = match[1] ? parseInt(match[1], 10) : 1;
    const sides = parseInt(match[2], 10);
    const modifier = match[3] ? parseInt(match[3], 10) : 0;

    if (count < 1 || count > 100 || sides < 2 || sides > 1000) return null;

    return { count, sides, modifier };
}

function rollDice(spec) {
    const rolls = [];
    let total = 0;

    for (let index = 0; index < spec.count; index += 1) {
        const value = 1 + Math.floor(Math.random() * spec.sides);
        rolls.push(value);
        total += value;
    }

    return { rolls, total: total + spec.modifier };
}

function renderResult(list, expression, result) {
    const item = document.createElement('li');
    item.className = 'catalog__person';

    const identity = document.createElement('div');
    identity.className = 'catalog__person-identity';

    const name = document.createElement('span');
    name.className = 'catalog__person-name';
    name.textContent = expression;
    identity.append(name);

    const total = document.createElement('span');
    total.className = 'catalog__badge catalog__badge--public';
    total.textContent = String(result.total);
    identity.append(total);

    item.append(identity);

    const detail = document.createElement('span');
    detail.className = 'catalog__card-text';
    detail.textContent = result.rolls.join(', ');
    item.append(detail);

    list.prepend(item);

    while (list.children.length > MAX_HISTORY) {
        list.lastElementChild.remove();
    }
}

export function initDiceRoller() {
    const root = document.querySelector('[data-dice-roller]');
    if (!root || initializedRoots.has(root)) return;
    initializedRoots.add(root);

    const form = root.querySelector('[data-dice-form]');
    const input = root.querySelector('[data-dice-input]');
    const status = root.querySelector('[data-dice-status]');
    const results = root.querySelector('[data-dice-results]');
    if (!form || !input || !results) return;

    form.addEventListener('submit', (event) => {
        event.preventDefault();

        const expression = input.value.trim();
        const spec = parseExpression(expression);

        if (!spec) {
            if (status) {
                status.textContent = 'Неверное выражение. Пример: 2d6+3 или d20.';
                status.className = 'catalog__message catalog__message--error';
            }
            return;
        }

        if (status) {
            status.textContent = '';
            status.className = 'catalog__message';
        }

        renderResult(results, expression, rollDice(spec));
    });
}