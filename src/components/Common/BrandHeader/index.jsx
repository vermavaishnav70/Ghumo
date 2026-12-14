import { Link, useLocation, useNavigate } from "react-router-dom";

import { useAuth } from "../../../context/AuthContext.jsx";
import { GhumoMark } from "../Icons.jsx";
import "./style.css";

const BrandHeader = () => {
  const { signOut, user } = useAuth();
  const location = useLocation();
  const navigate = useNavigate();

  const isSaved = location.pathname.startsWith("/saved-trips");
  const isChat =
    location.pathname.startsWith("/chat") ||
    location.pathname === "/planner" ||
    location.pathname === "/planner/";
  const isItinerary =
    location.pathname.startsWith("/itinerary") ||
    location.pathname.includes("/planner/itinerary") ||
    location.pathname.startsWith("/your-itinerary");
  const isExplore =
    location.pathname === "/" ||
    location.pathname.startsWith("/explore") ||
    location.pathname.includes("/planner/explore");

  return (
    <header className="brand-header">
      <div className="brand-header-container">
        <div className="brand-header-left">
          <Link to="/" className="brand-header-pill" aria-label="Ghumo Home">
            <GhumoMark size={26} />
            <span className="brand-name">Ghumo</span>
          </Link>
        </div>

        <div className="brand-header-center">
          <nav className="brand-nav" aria-label="Primary navigation">
            <button
              type="button"
              className={`brand-nav-link ${isExplore ? "active" : ""}`}
              onClick={() => navigate("/")}
            >
              Explore
            </button>
            <button
              type="button"
              className={`brand-nav-link ${isChat ? "active" : ""}`}
              onClick={() => navigate("/chat")}
            >
              Chat
            </button>
            <button
              type="button"
              className={`brand-nav-link ${isItinerary ? "active" : ""}`}
              onClick={() => navigate("/itinerary")}
            >
              Itinerary
            </button>
            <button
              type="button"
              className={`brand-nav-link ${isSaved ? "active" : ""}`}
              onClick={() => navigate("/saved-trips")}
            >
              Saved
            </button>
          </nav>
        </div>

        <div className="brand-header-right">
          {user ? (
            <button
              type="button"
              className="brand-signin-pill"
              onClick={() => signOut()}
            >
              Sign out
            </button>
          ) : (
            <Link to="/saved-trips" className="brand-signin-pill primary">
              Sign in
            </Link>
          )}
        </div>
      </div>
    </header>
  );
};

export default BrandHeader;
