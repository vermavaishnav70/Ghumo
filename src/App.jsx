import "./App.css";
import "./fonts/GeistVariableVF.ttf";
import { Suspense, lazy } from "react";
import { RouterProvider, createBrowserRouter } from "react-router-dom";
import Loading from "./components/Common/Loading/index.jsx";
import RouteErrorBoundary from "./components/RouteErrorBoundary/index.jsx";
import { AuthProvider } from "./context/AuthContext.jsx";

const ItineraryScreen = lazy(() => import("./components/ItineraryScreen"));
const SavedTripsScreen = lazy(() => import("./components/SavedTripsScreen/index.jsx"));
const PlannerWorkspace = lazy(() => import("./components/PlannerWorkspace/index.jsx"));
const NotFoundScreen = lazy(() => import("./components/NotFoundScreen/index.jsx"));

const withSuspense = (element) => (
  <Suspense fallback={<Loading />}>{element}</Suspense>
);

function App() {
  const router = createBrowserRouter([
    {
      path: "/",
      element: withSuspense(<PlannerWorkspace />),
      errorElement: <RouteErrorBoundary />,
    },
    {
      path: "/explore",
      element: withSuspense(<PlannerWorkspace />),
      errorElement: <RouteErrorBoundary />,
    },
    {
      path: "/chat",
      element: withSuspense(<PlannerWorkspace />),
      errorElement: <RouteErrorBoundary />,
    },
    {
      path: "/itinerary",
      element: withSuspense(<PlannerWorkspace />),
      errorElement: <RouteErrorBoundary />,
    },
    {
      path: "/bookings",
      element: withSuspense(<PlannerWorkspace />),
      errorElement: <RouteErrorBoundary />,
    },
    {
      path: "/your-itinerary",
      element: withSuspense(<ItineraryScreen />),
      errorElement: <RouteErrorBoundary />,
    },
    {
      path: "/planner",
      element: withSuspense(<PlannerWorkspace />),
      errorElement: <RouteErrorBoundary />,
    },
    {
      path: "/planner/explore",
      element: withSuspense(<PlannerWorkspace />),
      errorElement: <RouteErrorBoundary />,
    },
    {
      path: "/planner/itinerary",
      element: withSuspense(<PlannerWorkspace />),
      errorElement: <RouteErrorBoundary />,
    },
    {
      path: "/planner/bookings",
      element: withSuspense(<PlannerWorkspace />),
      errorElement: <RouteErrorBoundary />,
    },
    {
      path: "/saved-trips",
      element: withSuspense(<SavedTripsScreen />),
      errorElement: <RouteErrorBoundary />,
    },
    {
      path: "/saved-trips/:itineraryId",
      element: withSuspense(<ItineraryScreen />),
      errorElement: <RouteErrorBoundary />,
    },
    {
      path: "*",
      element: withSuspense(<NotFoundScreen />),
      errorElement: <RouteErrorBoundary />,
    },
  ]);

  return (
    <AuthProvider>
      <RouterProvider router={router} />
    </AuthProvider>
  );
}

export default App;
