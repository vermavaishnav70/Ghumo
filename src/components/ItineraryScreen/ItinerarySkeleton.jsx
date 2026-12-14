import BrandHeader from "../Common/BrandHeader/index.jsx";
import SkeletonBlock from "../Common/SkeletonBlock/index.jsx";
import "./style.css";

const ItinerarySkeleton = ({ liveStep = "" }) => {
  return (
    <div className="itinerary-screen">
      <BrandHeader />
      <div className="itinerary-skeleton-wrap">
        <div className="itinerary-toolbar">
          <div className="itinerary-toolbar-top">
            <div className="itinerary-toolbar-copy">
              {liveStep ? (
                <div className="itinerary-live-step-pill" role="status">
                  <span className="itinerary-support-tab-active-dot" />
                  <span>Agent Progress: {liveStep}</span>
                </div>
              ) : null}
              <SkeletonBlock className="itinerary-skeleton-title" />
              <SkeletonBlock className="itinerary-skeleton-subtitle" />
            </div>
            <div className="itinerary-toolbar-actions">
              <SkeletonBlock className="itinerary-skeleton-button" />
              <SkeletonBlock className="itinerary-skeleton-button" />
            </div>
          </div>
        </div>

        <div className="cards-wrapper">
          {[0, 1].map((idx) => (
            <div className="itinerary-skeleton-card" key={idx}>
              <div className="itinerary-skeleton-card-content">
                <SkeletonBlock className="itinerary-skeleton-card-title" />
                <SkeletonBlock className="itinerary-skeleton-card-activity" />
                <SkeletonBlock className="itinerary-skeleton-card-activity short" />
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
};

export default ItinerarySkeleton;
