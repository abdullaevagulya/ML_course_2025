import streamlit as st
import pandas as pd
import pickle
from pathlib import Path
import seaborn as sns
import matplotlib.pyplot as plt
import phik

st.set_page_config(page_title="EDA приложение", layout="wide")
st.title("Streamlit приложение для обзорного EDA")

st.sidebar.title("Навигация")

section = st.sidebar.radio(
    "Выберите раздел:",
    ["Графики", "Ознакомительные таблицы", "Предсказание модели"]
)

MODEL_DIR = Path(__file__).resolve().parent / "models"
MODEL_PATH = MODEL_DIR / "st_model.pkl"
FEATURE_NAMES_PATH = MODEL_DIR / "feature_names.pkl"

@st.cache_resource
def load_model():
    with open(MODEL_PATH, "rb") as f:
        model = pickle.load(f)
    with open(FEATURE_NAMES_PATH, "rb") as f:
        feature_names = pickle.load(f)
    return model, feature_names

def prepare_features(df, feature_names):
    missing_cols = set(feature_names) - set(df.columns)
    if missing_cols:
        raise ValueError(f"Отсутствуют признаки: {missing_cols}")
    return df[feature_names]

try:
    MODEL, FEATURE_NAMES = load_model()
except Exception as e:
    st.error(f"Ошибка загрузки модели: {e}")
    st.stop()

uploaded_file = st.file_uploader(
    "Загрузите CSV-файл с данными",
    type=["csv"]
)

if uploaded_file is not None:
    df_inference = pd.read_csv(uploaded_file)

    st.subheader("Первые 5 строк загруженных данных:")
    st.dataframe(df_inference.head())

    if section == "Ознакомительные таблицы":

        with st.expander("Названия признаков и их типы", expanded=True):
            st.dataframe(
                pd.DataFrame({
                    "Признак": df_inference.columns,
                    "Тип данных": df_inference.dtypes.astype(str)
                })
            )

        with st.expander("Describe для числовых признаков"):
            st.dataframe(
                df_inference.select_dtypes(include="number").describe()
            )

        with st.expander("Describe для категориальных признаков"):
            cat_df = df_inference.select_dtypes(exclude="number")

            if cat_df.shape[1] > 0:
                st.dataframe(cat_df.describe())
            else:
                st.info("Категориальные признаки отсутствуют")


    if section == "Графики":

        numeric_df = df_inference.select_dtypes(include="number")

        with st.expander("Pairplot"):
            if numeric_df.shape[1] > 1:
                fig = sns.pairplot(numeric_df)
                st.pyplot(fig)

        with st.expander("Корреляция Пирсона"):
            fig, ax = plt.subplots(figsize=(10, 8))
            sns.heatmap(numeric_df.corr(), annot=True, ax=ax)
            st.pyplot(fig)

        with st.expander("Корреляция Спирмена"):
            fig, ax = plt.subplots(figsize=(10, 8))
            sns.heatmap(numeric_df.corr(method="spearman"), annot=True, ax=ax)
            st.pyplot(fig)

        with st.expander("Корреляция Кендалла"):
            fig, ax = plt.subplots(figsize=(10, 8))
            sns.heatmap(numeric_df.corr(method="kendall"), annot=True, ax=ax)
            st.pyplot(fig)

        with st.expander("Phik корреляция"):
            if df_inference.shape[0] > 1:
                fig, ax = plt.subplots(figsize=(14, 14))
                ph = df_inference.phik_matrix()
                sns.heatmap(ph, cmap="Blues", annot=True, ax=ax)
                st.pyplot(fig)
            else:
                "PhiK matrix содержит только NaN, так как недостаточно данных"

        with st.expander("Boxplot для числовых признаков"):
            for col in numeric_df.columns:
                fig, ax = plt.subplots()
                sns.boxplot(x=df_inference[col], ax=ax)
                ax.set_title(f"Boxplot for {col}")
                st.pyplot(fig)

    if section == "Предсказание модели":

        try:
            X_prepared = prepare_features(df_inference, FEATURE_NAMES)
            predictions = MODEL.predict(X_prepared)

            df_result = df_inference.copy()
            df_result["prediction"] = predictions

            st.subheader("Результаты предсказания модели")
            st.dataframe(df_result)
        except Exception as e:
            st.error(f"Ошибка при предсказании: {e}")

        try:
            coefs = MODEL.named_steps["model"].coef_

            coef_df = pd.DataFrame({
                "Признак": FEATURE_NAMES,
                "Вес": coefs
            }).sort_values(by="Вес", key=abs, ascending=False)

            st.subheader("Таблица весов модели")
            st.dataframe(coef_df)

            st.subheader("Barplot весов модели")

            fig, ax = plt.subplots(figsize=(10, max(4, len(coef_df) * 0.3)))
            sns.barplot(
                data=coef_df,
                x="Вес",
                y="Признак",
                ax=ax
            )
            st.pyplot(fig)
        except Exception as e:
            st.error(f"Не удалось получить веса модели: {e}")

else:
    st.info("Пожалуйста, загрузите CSV-файл для начала анализа.")
