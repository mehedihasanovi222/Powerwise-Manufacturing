import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import { AppLayout } from '../components/layout/AppLayout.jsx';
import { ProtectedRoute } from '../components/auth/ProtectedRoute.jsx';
import { LoginPage } from '../pages/Login/LoginPage.jsx';
import { DashboardPage } from '../pages/Dashboard/DashboardPage.jsx';
import { EnergyAnalyticsPage } from '../pages/EnergyAnalytics/EnergyAnalyticsPage.jsx';
import { DemandForecastPage } from '../pages/DemandForecast/DemandForecastPage.jsx';
import { AnomalyDetectionPage } from '../pages/AnomalyDetection/AnomalyDetectionPage.jsx';
import { ProductionPlannerPage } from '../pages/ProductionPlanner/ProductionPlannerPage.jsx';
import { DataManagementPage } from '../pages/DataManagement/DataManagementPage.jsx';
import { ReportsPage } from '../pages/Reports/ReportsPage.jsx';
import { SettingsPage } from '../pages/Settings/SettingsPage.jsx';

export function AppRoutes() {
  return (
    <BrowserRouter>
      <Routes>
        <Route path="/login" element={<LoginPage />} />

        <Route
          element={
            <ProtectedRoute>
              <AppLayout />
            </ProtectedRoute>
          }
        >
          <Route path="/" element={<Navigate to="/dashboard" replace />} />
          <Route path="/dashboard" element={<DashboardPage />} />
          <Route path="/energy-analytics" element={<EnergyAnalyticsPage />} />
          <Route path="/demand-forecast" element={<DemandForecastPage />} />
          <Route path="/anomaly-detection" element={<AnomalyDetectionPage />} />
          <Route path="/production-planner" element={<ProductionPlannerPage />} />
          <Route path="/data-management" element={<DataManagementPage />} />
          <Route path="/reports" element={<ReportsPage />} />
          <Route path="/settings" element={<SettingsPage />} />
        </Route>

        <Route path="*" element={<Navigate to="/dashboard" replace />} />
      </Routes>
    </BrowserRouter>
  );
}
