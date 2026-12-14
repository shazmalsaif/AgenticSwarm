'use client';

import { useEffect, useRef } from 'react';
import { useApp } from '@/components/AppProvider';

interface HeadingEntry {
  el: HTMLElement;
  spans: HTMLElement[];
  lastLit: number;
}

export function ScrollController() {
  const { motion } = useApp();
  const motionRef = useRef(motion);
  motionRef.current = motion;

  useEffect(() => {
    const rawHeadings = Array.from(document.querySelectorAll<HTMLElement>('.scroll-shade-text'));
    const headings: HeadingEntry[] = [];

    for (const h of rawHeadings) {
      if (h.getAttribute('data-sr-wrapped') !== 'true') {
        const rawText = (h.textContent || '').trim();
        if (!rawText) continue;

        h.setAttribute('aria-label', rawText);
        h.setAttribute('data-sr-wrapped', 'true');
        h.textContent = '';

        const words = rawText.split(/\s+/);
        const fragment = document.createDocumentFragment();
        const spans: HTMLElement[] = [];
        for (let idx = 0; idx < words.length; idx += 1) {
          const span = document.createElement('span');
          span.className = 'sr-word';
          span.setAttribute('aria-hidden', 'true');
          span.textContent = idx < words.length - 1 ? `${words[idx]} ` : words[idx];
          fragment.appendChild(span);
          spans.push(span);
        }
        h.appendChild(fragment);
        headings.push({ el: h, spans, lastLit: -1 });
      } else {
        headings.push({
          el: h,
          spans: Array.from(h.querySelectorAll<HTMLElement>('.sr-word')),
          lastLit: -1,
        });
      }
    }

    const blocks = Array.from(document.querySelectorAll<HTMLElement>('.reveal-block'));
    const heroEl = document.getElementById('home');
    let revealObserver: IntersectionObserver | null = null;
    let heroObserver: IntersectionObserver | null = null;

    if (typeof IntersectionObserver !== 'undefined') {
      revealObserver = new IntersectionObserver(
        (entries) => {
          for (const entry of entries) {
            if (entry.isIntersecting) {
              entry.target.classList.add('in-view');
              revealObserver?.unobserve(entry.target);
            }
          }
        },
        { threshold: 0.1 },
      );
      for (const el of blocks) {
        revealObserver.observe(el);
      }

      if (heroEl) {
        heroObserver = new IntersectionObserver(
          (entries) => {
            const first = entries[0];
            if (first) {
              heroEl.classList.toggle('offscreen', !first.isIntersecting);
            }
          },
          { threshold: 0.01 },
        );
        heroObserver.observe(heroEl);
      }
    } else {
      for (const el of blocks) {
        el.classList.add('in-view');
      }
    }

    const progressEl = document.getElementById('scroll-progress-bar');
    const wellEl = document.querySelector<HTMLElement>('.product-well');
    const mediaQuery =
      typeof window.matchMedia === 'function'
        ? window.matchMedia('(prefers-reduced-motion: reduce)')
        : null;

    let cachedVh = window.innerHeight || 800;
    let cachedMaxScroll = Math.max(1, document.documentElement.scrollHeight - cachedVh);
    let rafId = 0;
    let rafPending = false;

    const refreshLayoutCache = () => {
      cachedVh = window.innerHeight || 800;
      cachedMaxScroll = Math.max(1, document.documentElement.scrollHeight - cachedVh);
    };

    const updateScrollVisuals = () => {
      rafPending = false;
      const reduced = Boolean(mediaQuery?.matches);
      const isPaused =
        motionRef.current === 'paused' ||
        document.documentElement.getAttribute('data-motion') === 'paused' ||
        reduced;

      const sy = window.scrollY || window.pageYOffset || 0;
      const startY = cachedVh * 0.88;
      const endY = cachedVh * 0.42;
      const spanRange = Math.max(1, startY - endY);

      // Batch all rect reads first
      const rects = headings.map((item) => item.el.getBoundingClientRect());

      // Writes after reads
      if (progressEl && !progressEl.classList.contains('booting')) {
        const docRatio = Math.max(0, Math.min(1, sy / cachedMaxScroll));
        progressEl.style.transform = `scaleX(${docRatio.toFixed(4)})`;
      }

      if (wellEl) {
        if (isPaused || sy <= 2 || sy > 900) {
          if (wellEl.style.transform) wellEl.style.transform = '';
        } else {
          const depth = Math.min(1, sy / 600);
          const ty = (-18 * depth).toFixed(2);
          const sc = (1 - 0.015 * depth).toFixed(4);
          wellEl.style.transform = `translate3d(0, ${ty}px, 0) scale(${sc})`;
        }
      }

      for (let hIdx = 0; hIdx < headings.length; hIdx += 1) {
        const item = headings[hIdx];
        const spans = item.spans;
        if (!spans.length) continue;

        if (isPaused) {
          if (item.lastLit !== spans.length) {
            for (let k = 0; k < spans.length; k += 1) spans[k].classList.add('lit');
            item.lastLit = spans.length;
          }
          continue;
        }

        const rect = rects[hIdx];
        let litCount: number;
        if (rect.top > cachedVh + 40) {
          litCount = 0;
        } else if (rect.top <= endY) {
          litCount = spans.length;
        } else {
          const prog = Math.max(0, Math.min(1, (startY - rect.top) / spanRange));
          litCount = Math.round(prog * spans.length);
        }

        if (litCount === item.lastLit) continue;
        item.lastLit = litCount;
        for (let i = 0; i < spans.length; i += 1) {
          spans[i].classList.toggle('lit', i < litCount);
        }
      }
    };

    const scheduleUpdate = () => {
      if (!rafPending) {
        rafPending = true;
        rafId = window.requestAnimationFrame(updateScrollVisuals);
      }
    };

    const onResize = () => {
      refreshLayoutCache();
      scheduleUpdate();
    };

    const bootTimer = window.setTimeout(() => {
      if (progressEl) progressEl.classList.remove('booting');
      refreshLayoutCache();
      updateScrollVisuals();
    }, 550);

    window.addEventListener('scroll', scheduleUpdate, { passive: true });
    window.addEventListener('resize', onResize, { passive: true });
    mediaQuery?.addEventListener('change', onResize);
    updateScrollVisuals();

    return () => {
      window.clearTimeout(bootTimer);
      if (rafId) window.cancelAnimationFrame(rafId);
      revealObserver?.disconnect();
      heroObserver?.disconnect();
      window.removeEventListener('scroll', scheduleUpdate);
      window.removeEventListener('resize', onResize);
      mediaQuery?.removeEventListener('change', onResize);
    };
  }, []);

  useEffect(() => {
    const mediaQuery =
      typeof window.matchMedia === 'function'
        ? window.matchMedia('(prefers-reduced-motion: reduce)')
        : null;
    const isPaused = motion === 'paused' || Boolean(mediaQuery?.matches);
    const wellEl = document.querySelector<HTMLElement>('.product-well');
    if (wellEl && isPaused) wellEl.style.transform = '';

    if (isPaused) {
      document.querySelectorAll<HTMLElement>('.sr-word').forEach((s) => s.classList.add('lit'));
    } else {
      window.dispatchEvent(new Event('scroll'));
    }
  }, [motion]);

  return null;
}
