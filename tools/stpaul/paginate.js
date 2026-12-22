/* Browser-only layout pass. No rewriting, font shrinking, or text splitting.
 * Each source page is a logical section; continuations stay within that section.
 * The output is static HTML, consumed by the independent fit and PDF checks.
 */
function paginate(doc) {
  // A sheet that is one picture has no text to flow and no footer. It keeps
  // its place, and a wide picture turns so it fills the paper.
  const plates = [...doc.querySelectorAll('body > .plate-page')];
  for (const page of plates) {
    const img = page.querySelector('img');
    page.classList.toggle('turned', img.naturalWidth > img.naturalHeight);
  }
  let originals = [...doc.querySelectorAll('body > .page:not(.plate-page)')];
  const running = doc.querySelector('#continuation-header')?.content.firstElementChild;
  if (!originals.length || !running) throw Error('Missing pages or continuation header. Rebuild the sheets.');
  const footer = originals.at(-1).querySelector('footer.sheet');
  if (!footer) throw Error('Missing sheet footer.');

  const isFurniture = el => el.matches('header, footer.sheet, .theme');
  const bodies = page => [...page.querySelector('.inner').children].filter(el => !isFurniture(el));
  // Two columns side by side run down the sheet together, so what is left of
  // each goes on to the next sheet. The left ones are marked, and the words
  // are checked down each side: nothing lost, nothing out of its order.
  for (const page of originals) {
    for (const el of page.querySelectorAll('.frame:not(.one) > .rail, .bands.ruled > :first-child')) {
      el.dataset.side = 'left';
    }
  }
  const squeeze = text => text.replace(/\s+/g, '');
  const signature = pages => {
    const left = [], main = [];
    for (const el of pages.flatMap(bodies)) {
      const copy = el.cloneNode(true);
      for (const side of copy.querySelectorAll('[data-side]')) {
        left.push(side.textContent);
        side.remove();
      }
      main.push(copy.textContent);
    }
    return squeeze(main.join('')) + '\n' + squeeze(left.join(''));
  };
  const images = pages => pages.flatMap(bodies).flatMap(el =>
    [...el.querySelectorAll('img')].map(img => img.getAttribute('src'))).sort().join('\n');
  const before = signature(originals), beforeImages = images(originals);
  let result = [];
  // The last sheet of a part that ran over, for the next part to finish.
  let carried = null;

  // A lesson step, verse panel, passage, picture, or writing area travels whole.
  // Ordinary sections can break between paragraphs and list items. A block too
  // tall even for a fresh page fails explicitly rather than clipping or shrinking.
  const atomic = '.step, .navy, .tint, .said, .qa, .stanza, .draw, .scripture, .pair, .art, .lines, p, li, h1, h2, h3';
  function leaves(el, ancestors = []) {
    if (el.matches(atomic) || !el.children.length || [...el.childNodes].some(
        n => n.nodeType === 3 && n.textContent.trim())) {
      return [{el, ancestors}];
    }
    return [...el.children].flatMap(child => leaves(child, [...ancestors, el]));
  }

  function fits(page) {
    const inner = page.querySelector('.inner');
    const foot = page.querySelector('footer.sheet');
    const box = page.getBoundingClientRect();
    const bottom = box.bottom - parseFloat(doc.defaultView.getComputedStyle(inner).paddingBottom);
    if (foot.getBoundingClientRect().bottom > bottom + 0.5) return false;
    if (page.scrollHeight > page.clientHeight + 2) return false;
    // Nothing may reach the footer, whatever kind of block it is.
    if ([...inner.children].some(el => el !== foot && el.getBoundingClientRect().bottom >
        foot.getBoundingClientRect().top + 0.5)) return false;
    return [...page.querySelectorAll('.frame, .rail, .stack, .scripture, .cols, .bands')].every(
      el => el.scrollWidth <= el.clientWidth + 2 && el.getBoundingClientRect().bottom <=
        foot.getBoundingClientRect().top + 0.5);
  }

  function layOut() {
  result = [];
  carried = null;
  for (const original of originals) {
    const chunks = bodies(original).flatMap(el => leaves(el));
    const groups = [];
    // A line that leads into something stays with it: "What you need." with
    // its list, and a question set in bold with its answer.
    const leads = i => {
      const el = chunks[i].el, next = chunks[i + 1]?.el;
      if (!next) return false;
      // A verse stays with the question asked of it, and "Then close with
      // the Benediction:" with the Benediction.
      if (el.matches('.said') && next.matches('p, .lines, .said')) return true;
      if (!el.matches('p')) return false;
      if (next.matches('.tint') && el.textContent.trim().endsWith(':')) return true;
      if (next.matches('li, .lines, .draw')) return true;
      return next.matches('p') && el.children.length === 1 &&
        el.firstElementChild.matches('strong') &&
        el.firstElementChild.textContent === el.textContent;
    };
    // Keep a heading with the next printable block, including nested headings.
    for (let i = 0; i < chunks.length; i++) {
      const group = [chunks[i]];
      while (i + 1 < chunks.length &&
             (group.at(-1).el.matches('h1, h2, h3') || leads(i))) {
        group.push(chunks[++i]);
      }
      groups.push(group);
    }
    const sourceInner = original.querySelector('.inner');
    let first = !carried;
    let page = carried?.page ?? null;
    const shape = carried?.shape ?? original;
    function assemble(accepted, final = false) {
      const next = shape.cloneNode(false);
      for (const mark of original.querySelectorAll(':scope > .draft-mark')) next.append(mark.cloneNode(true));
      const inner = sourceInner.cloneNode(false);
      next.append(inner);
      if (first) {
        for (const el of sourceInner.children) {
          if (el.matches('header, .theme')) inner.append(el.cloneNode(true));
        }
      } else inner.append(running.cloneNode(true));

      const clones = new Map();
      function container(source, parent) {
        if (clones.has(source)) return clones.get(source);
        const copy = source.cloneNode(false);
        clones.set(source, copy);
        parent.append(copy);
        // Preserve both grid tracks even when only one column continues. This
        // keeps type and line wrapping identical to the source skeleton.
        if (source.matches('.frame:not(.one), .bands.two, .bands.three, .pair')) {
          for (const col of source.children) {
            const shell = col.cloneNode(false);
            clones.set(col, shell);
            copy.append(shell);
          }
        }
        return copy;
      }
      for (const {el, ancestors} of accepted.flat()) {
        let parent = inner;
        for (const ancestor of ancestors) parent = container(ancestor, parent);
        const existing = clones.get(el);
        if (existing) existing.replaceWith(el.cloneNode(true));
        else parent.append(el.cloneNode(true));
      }
      // A column with nothing left in it gives its width to the other.
      const empty = el => !el.children.length && !el.textContent.trim();
      if (!first) {
        for (const frame of inner.querySelectorAll('.frame:not(.one)')) {
          const rail = frame.querySelector(':scope > .rail');
          if (rail && empty(rail)) { rail.remove(); frame.classList.add('one'); }
        }
        for (const band of inner.querySelectorAll('.bands.two')) {
          const spare = [...band.children].filter(empty);
          if (spare.length === 1) { spare[0].remove(); band.classList.remove('two'); }
        }
      }
      const foot = footer.cloneNode(true);
      if (!final) foot.querySelectorAll('.credit').forEach(el => el.remove());
      inner.append(foot);
      if (page) page.replaceWith(next);
      else original.before(next);
      page = next;
    }

    // A section set in columns, or a band of two, should not leave its first
    // paragraph alone at the foot of a sheet or its last alone on the next.
    // When it would, and the part already set is short, the whole of it goes
    // over. Returns how many groups to hand on.
    function pullBack(accepted, pending) {
      const unit = group => group.at(-1).ancestors.find(a => a.matches('.cols, .bands.ruled'));
      const at = unit(pending[0]);
      if (!at) return 0;
      let set = 0;
      while (set < accepted.length && unit(accepted.at(-1 - set)) === at) set++;
      if (!set || set === accepted.length) return 0;
      const left = pending.filter(g => unit(g) === at).length;
      if (set > 1 && left > 1) return 0;
      assemble(accepted);
      const whole = page.getBoundingClientRect().height;
      const tall = [...page.querySelectorAll('.cols, .bands.ruled')].at(-1)
        .getBoundingClientRect().height;
      return tall < whole * 0.4 ? set : 0;
    }

    let accepted = carried?.accepted ?? [];
    let ran = Boolean(carried);
    carried = null;
    const side = group => group[0].ancestors.find(a => a.dataset.side) ?? null;
    const last = original === originals.at(-1);
    let pending = groups;
    while (pending.length) {
      // `held` is what a full left column still has to say. Its neighbour
      // goes on filling this sheet; nothing after the pair may pass it.
      const held = [];
      let blocked = null, at = 0;
      for (; at < pending.length; at++) {
        const group = pending[at];
        if (blocked && side(group) === blocked) { held.push(group); continue; }
        if (blocked && !group[0].ancestors.includes(blocked.parentElement)) break;
        assemble([...accepted, group], last && !held.length && at === pending.length - 1);
        if (fits(page)) { accepted.push(group); continue; }
        if (side(group) && accepted.length) {
          blocked = side(group);
          held.push(group);
          continue;
        }
        break;
      }
      pending = [...held, ...pending.slice(at)];
      if (!pending.length) break;
      if (!accepted.length) {
        const block = pending[0].at(-1).el;
        throw Error(`A whole ${block.className || block.tagName.toLowerCase()} block cannot fit on a page. ` +
          'No text was removed; review the block or its layout.');
      }
      const back = pullBack(accepted, pending);
      if (back) {
        pending = [...accepted.slice(-back), ...pending];
        accepted = accepted.slice(0, -back);
      }
      assemble(accepted);
      result.push(page);
      first = false;
      ran = true;
      page = null;
      accepted = [];
    }
    if (!page) assemble([], original === originals.at(-1));
    // Each part opens its own sheet, as the design has it, until one runs
    // over. Then the next part goes on from where it stopped, rather than
    // leaving most of a sheet blank.
    if (ran && !first && original !== originals.at(-1)) {
      carried = {page, accepted, shape: original.cloneNode(true)};
      original.remove();
      continue;
    }
    result.push(page);
    original.remove();
  }
  }

  // Same type, closer set, when that saves a sheet of paper.
  const source = originals.map(p => p.cloneNode(true));
  layOut();
  function attempt(dress) {
    const best = result;
    const swap = pages => {
      const anchor = doc.createComment('');
      result[0].before(anchor);
      result.forEach(p => p.remove());
      anchor.before(...pages);
      anchor.remove();
    };
    originals = source.map(p => p.cloneNode(true));
    originals.forEach(dress);
    swap(originals);
    layOut();
    if (result.length >= best.length) { swap(best); result = best; }
  }
  const tight = p => p.classList.add('tight');
  if (result.length > source.length) attempt(tight);
  // A student handout is one sheet of paper, front and back. When its second
  // page runs over, the rail goes across the top of it and the activities
  // stand side by side beneath.
  const abreast = p => p.querySelectorAll('.frame.second').forEach(f => f.classList.add('abreast'));
  if (source.some(p => p.querySelector('.frame.second'))) {
    if (result.length > 2) attempt(abreast);
    if (result.length > 2) attempt(p => { abreast(p); tight(p); });
  }
  // The sheets with room to spare take their full spacing back.
  for (const page of result) {
    if (!page.classList.contains('tight')) continue;
    page.classList.remove('tight');
    if (!fits(page)) page.classList.add('tight');
  }
  if (signature(result) !== before || images(result) !== beforeImages) {
    throw Error('Pagination changed content. Refusing to write the sheet.');
  }
  doc.querySelectorAll('[data-side]').forEach(el => el.removeAttribute('data-side'));
  result.forEach((page, i) => {
    const foot = page.querySelector('footer.sheet');
    foot.querySelector('.line > :last-child').textContent = `Page ${i + 1} of ${result.length}`;
    if (i < result.length - 1) foot.querySelectorAll('.credit').forEach(el => el.remove());
    if (!fits(page)) throw Error(`Final page ${i + 1} does not fit.`);
  });
  // HTML parsing places trailing document whitespace in the body. Canonicalise
  // that furniture so repeated layout passes do not add a newline each time.
  [...doc.body.childNodes].filter(n => n.nodeType === 3 && !n.textContent.trim()).forEach(n => n.remove());
  return {pages: result.length + plates.length, html: '<!DOCTYPE html>\n' + doc.documentElement.outerHTML + '\n'};
}
