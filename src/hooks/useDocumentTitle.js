import { useEffect } from 'react';

export function useDocumentTitle(title) {
  useEffect(() => {
    const previous = document.title;
    document.title = title ? `${title} — PowerWise` : 'PowerWise — Industrial Energy Intelligence Platform';
    return () => {
      document.title = previous;
    };
  }, [title]);
}
