import ActivityCard from "../ActivityCard";
import { convertUsdAmount, formatCurrencyAmount } from "../../../utils/currency.js";
import "./style.css";

const Card = ({ itinerary, currency = "USD", fxRate = 1 }) => {
  const activities = itinerary?.activities || [];
  const dayTotalUsd = activities.reduce(
    (sum, item) => sum + (Number(item?.price) || 0),
    0
  );
  const dayTotalDisplay = convertUsdAmount(dayTotalUsd, {
    displayCurrency: currency,
    localCurrency: currency,
    fxRate,
  });

  return (
    <article className="timeline-day-card">
      <div className="timeline-day-header">
        <div className="timeline-day-title-row">
          <h3 className="timeline-day-badge">{itinerary.day}</h3>
          <span className="timeline-day-count tabular">
            {activities.length} scheduled stops
          </span>
        </div>
        <div className="timeline-day-subtotal tabular">
          Est. activities:{" "}
          <strong>{formatCurrencyAmount(dayTotalDisplay, currency)}</strong> /
          person
        </div>
      </div>

      <div className="timeline-activities-list">
        {activities.map((activity, index) => (
          <ActivityCard
            key={index}
            activity={activity}
            activityNumber={index + 1}
            isLast={index === activities.length - 1}
            currency={currency}
            fxRate={fxRate}
          />
        ))}
      </div>
    </article>
  );
};

export default Card;
