import { canonicalUrlIdentity } from "./urlIdentity.js";

const STOPWORDS = new Set([
  "a", "about", "after", "all", "also", "an", "and", "any", "are", "as", "at", "be", "been", "before",
  "being", "between", "both", "but", "by", "can", "could", "did", "do", "does", "during", "each", "for",
  "from", "had", "has", "have", "he", "her", "his", "how", "i", "if", "in", "into", "is", "it", "its",
  "may", "might", "more", "most", "must", "no", "not", "of", "on", "once", "only", "or", "other", "our",
  "out", "over", "same", "she", "should", "so", "some", "such", "than", "that", "the", "their", "them",
  "then", "there", "these", "they", "this", "those", "through", "to", "too", "under", "until", "up", "was",
  "we", "were", "what", "when", "where", "which", "while", "who", "why", "will", "with", "would", "you", "your",
]);

function terms(text) {
  const tokens = [...text.toLowerCase().matchAll(/[\p{L}\p{N}]+(?:['’][\p{L}\p{N}]+)?/gu)].map(([token]) => token);
  const meaningful = new Set(tokens.filter((token) => !STOPWORDS.has(token) && token.length > 1));
  return meaningful.size ? meaningful : new Set(tokens);
}

function lexicalScore(claimTerms, text) {
  if (!claimTerms.size) return 0;
  const passageTerms = terms(text);
  let overlaps = 0;
  for (const term of claimTerms) if (passageTerms.has(term)) overlaps += 1;
  return overlaps / claimTerms.size;
}

export function selectPassagesForAnalysis(passages, claim, maxItems = 200) {
  const limit = Math.max(0, Math.floor(maxItems));
  if (passages.length <= limit) {
    return { passages: [...passages], availableCount: passages.length, selectedCount: passages.length };
  }

  const claimTerms = terms(claim);
  const bySource = new Map();
  passages.forEach((passage, index) => {
    const identity = canonicalUrlIdentity(passage.source_url);
    const group = bySource.get(identity) || { firstIndex: index, items: [] };
    group.items.push({ passage, index, score: lexicalScore(claimTerms, passage.text) });
    bySource.set(identity, group);
  });

  const groups = [...bySource.values()];
  for (const group of groups) {
    group.items.sort((left, right) => right.score - left.score || left.index - right.index);
  }
  groups.sort((left, right) => right.items[0].score - left.items[0].score || left.firstIndex - right.firstIndex);

  const selected = [];
  for (let depth = 0; selected.length < limit; depth += 1) {
    let added = false;
    for (const group of groups) {
      const item = group.items[depth];
      if (!item) continue;
      selected.push(item);
      added = true;
      if (selected.length === limit) break;
    }
    if (!added) break;
  }

  selected.sort((left, right) => left.index - right.index);
  return {
    passages: selected.map(({ passage }) => passage),
    availableCount: passages.length,
    selectedCount: selected.length,
  };
}
