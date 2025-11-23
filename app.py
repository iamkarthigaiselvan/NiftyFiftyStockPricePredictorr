from flask import Flask, request, render_template, jsonify
import joblib
import tensorflow as tf
import numpy as np
from tensorflow.keras.layers import Layer
import yfinance as yf
from datetime import datetime, timedelta

import calendar
import pandas as pd

class ExpandDims(Layer):
    def __init__(self, axis=-1, **kwargs):
        super().__init__(**kwargs)
        self.axis = axis

    def call(self, inputs):
        return tf.expand_dims(inputs, axis=self.axis)

    def compute_output_shape(self, input_shape):
        return input_shape + (1,)

def get_nifty_data(start_date, end_date, required_days=10):
    nifty50 = "^NSEI"
    df = yf.download(nifty50, start=start_date, end=end_date)
    trading_days = df.index.strftime('%Y-%m-%d').tolist()

    if len(trading_days) < required_days:
        additional_days = required_days - len(trading_days)
        new_start_date = (datetime.strptime(start_date, "%Y-%m-%d") - timedelta(days=additional_days * 2)).strftime("%Y-%m-%d")
        df = yf.download(nifty50, start=new_start_date, end=end_date)

    return df

def get_trading_days_in_month(year, month):
    # Get first and last day of the month
    first_day = datetime(year, month, 1)
    if month == 12:
        last_day = datetime(year + 1, 1, 1) - timedelta(days=1)
    else:
        last_day = datetime(year, month + 1, 1) - timedelta(days=1)

    # Format dates for yfinance
    start_date = first_day.strftime("%Y-%m-%d")
    end_date = last_day.strftime("%Y-%m-%d")

    # Get NIFTY data for the month
    df = yf.download("^NSEI", start=start_date, end=end_date)

    # Return trading days and closing prices
    trading_days = df.index.strftime('%Y-%m-%d').tolist()
    # Cast each date to Timestamp to ensure .strftime works
    closing_prices = {
        pd.to_datetime(date).strftime('%Y-%m-%d'): price
        for date, price in df['Close'].items()
        if isinstance(date, (pd.Timestamp, datetime))
    }

    return trading_days, closing_prices


def get_previous_trading_days(date_str, num_days=10):
    # Convert string to datetime
    target_date = datetime.strptime(date_str, "%Y-%m-%d")

    # Calculate a start date that's likely to include enough trading days
    start_date = (target_date - timedelta(days=num_days * 2)).strftime("%Y-%m-%d")
    end_date = date_str

    # Get data
    df = yf.download("^NSEI", start=start_date, end=end_date)

    # Get the last n trading days
    if len(df) >= num_days:
        df = df.iloc[-num_days:]

    # Use .values.tolist() to convert the Series to a list
    return df['Close'].values.tolist()


def predict_next_price(closing_prices, scaler, modeltag='5'):
    closing_prices = np.array(closing_prices).reshape(-1, 1)
    closing_prices_scaled = scaler.transform(closing_prices).flatten()

    model_10 = tf.keras.models.load_model(f'Model/model[10,RS,{modeltag}].keras',
                                          custom_objects={'ExpandDims': ExpandDims})
    model_6 = tf.keras.models.load_model(f'Model/model[6,RS,{modeltag}].keras',
                                         custom_objects={'ExpandDims': ExpandDims})
    model_3 = tf.keras.models.load_model(f'Model/model[3,RS,{modeltag}].keras',
                                         custom_objects={'ExpandDims': ExpandDims})

    X_10 = closing_prices_scaled[-10:].reshape(1, 10) if len(closing_prices_scaled) >= 10 else None
    X_6 = closing_prices_scaled[-6:].reshape(1, 6) if len(closing_prices_scaled) >= 6 else None
    X_3 = closing_prices_scaled[-3:].reshape(1, 3) if len(closing_prices_scaled) >= 3 else None

    predictions = []
    if X_10 is not None:
        pred_10_scaled = model_10.predict(X_10, verbose=0)[0][0]
        predictions.append(pred_10_scaled)
    if X_6 is not None:
        pred_6_scaled = model_6.predict(X_6, verbose=0)[0][0]
        predictions.append(pred_6_scaled)
    if X_3 is not None:
        pred_3_scaled = model_3.predict(X_3, verbose=0)[0][0]
        predictions.append(pred_3_scaled)

    if not predictions:
        return None

    avg_pred_scaled = np.mean(predictions)
    avg_pred_unscaled = scaler.inverse_transform([[avg_pred_scaled]])[0][0]
    return avg_pred_unscaled

def is_market_hours():
    now = datetime.now()
    ist_hour = (now.hour + 5) % 24
    ist_minute = (now.minute + 30) % 60
    is_weekday = now.weekday() < 5
    is_trading_time = (10 <= ist_hour < 15) or (ist_hour == 15 and ist_minute == 0)
    return is_weekday and is_trading_time

def perform_rolling_predictions(start_date, end_date, scaler):
    """Perform rolling predictions for each trading day in the range"""
    df = get_nifty_data(start_date, end_date)

    # Need at least 11 days of data (10 for input, 1 for prediction)
    if len(df) <= 11:
        return {"error": "Not enough data for rolling predictions"}

    actual_prices = []
    predicted_prices = []
    dates = []

    for i in range(10, len(df)):
        # Convert the 10-day window to a list of floats
        input_data = df['Close'].iloc[i - 10:i].values.tolist()
        # Extract the actual price for the current day and convert to float
        actual_price = float(df['Close'].iloc[i])
        # Format the current date as a string
        current_date = df.index[i].strftime('%Y-%m-%d')

        # Make prediction (ensure the returned value is a scalar float)
        prediction = predict_next_price(input_data, scaler)
        if prediction is not None:
            prediction = float(prediction)

        actual_prices.append(actual_price)
        predicted_prices.append(prediction)
        dates.append(current_date)

    # Ensure all numbers are native Python types before jsonify
    actual_prices = [float(x) for x in actual_prices]
    predicted_prices = [float(x) if x is not None else None for x in predicted_prices]

    return {
        "dates": dates,
        "actual": actual_prices,
        "predicted": predicted_prices
    }

app = Flask(__name__, template_folder='templates')

@app.route("/")
def home():
    today = datetime.now()
    year = today.year
    month = today.month
    trading_days, closing_prices = get_trading_days_in_month(year, month)
    month_name = calendar.month_name[month]
    return render_template("index.html",
                           trading_days=trading_days,
                           current_month=f"{month_name} {year}",
                           year=year,
                           month=month,
                           current_date=today.strftime('%Y-%m-%d'),
                           stock_data={},
                           predicted_price=None,
                           actual_price=None)

@app.route("/get_month_data", methods=["POST"])
def get_month_data():
    year = int(request.form['year'])
    month = int(request.form['month'])
    trading_days, closing_prices = get_trading_days_in_month(year, month)
    month_name = calendar.month_name[month]
    return jsonify({
        "trading_days": trading_days,
        "closing_prices": closing_prices,
        "month_display": f"{month_name} {year}"
    })


@app.route("/predict_historical", methods=["POST"])
def predict_historical():
    selected_date = request.form['selected_date']
    # Convert selected_date to datetime for calculations
    date_obj = datetime.strptime(selected_date, "%Y-%m-%d")

    # Get previous 10 trading days before the selected date
    closing_prices = get_previous_trading_days(selected_date)
    if len(closing_prices) < 10:
        return jsonify({
            "error": "Not enough historical data available for prediction"
        })

    # Load scaler and make prediction
    scaler = joblib.load('Model/RobustScaler[5].save')
    predicted_price = predict_next_price(closing_prices, scaler, '5')

    # Get the actual price for the selected date (using next day to capture the market close)
    end_date = (date_obj + timedelta(days=1)).strftime("%Y-%m-%d")
    df = yf.download("^NSEI", start=selected_date, end=end_date)

    # Use .iloc[0] to safely access the first closing price and convert to float
    actual_price = float(df['Close'].iloc[0]) if not df.empty else None

    return jsonify({
        "selected_date": selected_date,
        "predicted_price": round(predicted_price, 2) if predicted_price else None,
        "actual_price": round(actual_price, 2) if actual_price is not None else None,
        "difference": round(predicted_price - actual_price, 2) if predicted_price and actual_price is not None else None
    })


@app.route("/predict_current", methods=["GET"])
def predict_current():
    today = datetime.now().strftime("%Y-%m-%d")
    start_date = (datetime.now() - timedelta(days=20)).strftime("%Y-%m-%d")
    df = yf.download("^NSEI", start=start_date, end=today)

    if len(df) < 10:
        return jsonify({
            "error": "Not enough historical data available for prediction"
        })

    closing_prices = df['Close'].values.tolist()  # ensures a list of numbers
    is_open = is_market_hours()

    scaler = joblib.load('Model/RobustScaler[5].save')
    predicted_price = predict_next_price(closing_prices, scaler, '5')

    today_data = yf.download("^NSEI", start=today, end=(datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d"))
    actual_price = float(today_data['Close'].iloc[0]) if not today_data.empty else None

    # Ensure predicted_price is converted to a float
    predicted_price = float(predicted_price) if predicted_price is not None else None

    difference = float(
        round(predicted_price - actual_price, 2)) if predicted_price is not None and actual_price is not None else None

    return jsonify({
        "date": today,
        "predicted_price": round(predicted_price, 2) if predicted_price is not None else None,
        "actual_price": round(actual_price, 2) if actual_price is not None else None,
        "market_status": "open" if is_open else "closed",
        "difference": difference
    })


@app.route("/rolling_prediction", methods=["POST"])
def rolling_prediction():
    start_date = request.form['start_date']
    end_date = request.form['end_date']
    df = get_nifty_data(start_date, end_date)
    if len(df) < 10:
        return jsonify({
            "error": "Selected date range does not contain enough trading days"
        })
    scaler = joblib.load('Model/RobustScaler[5].save')
    results = perform_rolling_predictions(start_date, end_date, scaler)
    return jsonify(results)

if __name__ == "__main__":
    app.run(debug=True, port=5000)
