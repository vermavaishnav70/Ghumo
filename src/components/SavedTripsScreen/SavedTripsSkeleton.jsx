import BrandHeader from "../Common/BrandHeader/index.jsx";
import SkeletonBlock from "../Common/SkeletonBlock/index.jsx";
import "./style.css";

const SavedTripsSkeleton = () => {
  return (
    <div className="saved-trips-screen">
      <BrandHeader />

      <main className="saved-main">
        <div className="saved-hero-row">
          <div>
            <SkeletonBlock className="saved-skeleton-eyebrow" />
            <SkeletonBlock className="saved-skeleton-title" />
            <SkeletonBlock className="saved-skeleton-subtitle" />
          </div>
          <SkeletonBlock className="saved-skeleton-cta" />
        </div>

        <div className="saved-grid">
          {[0, 1, 2].map((idx) => (
            <div className="saved-card" key={idx}>
              <div className="saved-card-body">
                <div className="saved-card-head">
                  <SkeletonBlock className="saved-skeleton-swatch" />
                  <SkeletonBlock className="saved-skeleton-version" />
                </div>
                <SkeletonBlock className="saved-skeleton-card-title" />
                <SkeletonBlock className="saved-skeleton-card-summary" />
                <div className="saved-card-pills">
                  <SkeletonBlock className="saved-skeleton-chip" />
                  <SkeletonBlock className="saved-skeleton-chip" />
                </div>
              </div>
              <div className="saved-card-footer">
                <SkeletonBlock className="saved-skeleton-footer-link" />
                <SkeletonBlock className="saved-skeleton-footer-del" />
              </div>
            </div>
          ))}
        </div>
      </main>
    </div>
  );
};

export default SavedTripsSkeleton;
