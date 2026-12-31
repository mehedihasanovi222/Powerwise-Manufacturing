import { Navigate, useLocation } from 'react-router-dom';
import { useAuth } from '../../context/AuthContext.jsx';

/**
 * Protects workspace routes whenever the FastAPI backend is configured.
 * When VITE_API_BASE_URL is unset (browser-only preview), routes remain viewable
 * in clearly labeled unauthenticated local mode without simulating a signed-in user.
 */
export function ProtectedRoute({ children }) {
  const { backendConfigured, isAuthenticated } = useAuth();
  const location = useLocation();

  if (backendConfigured && !isAuthenticated) {
    return <Navigate to="/login" state={{ from: location.pathname }} replace />;
  }

  return children;
}
