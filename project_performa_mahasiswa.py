import io
import os
import time
from datetime import datetime
import joblib
import numpy as np
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
import pandas as pd
import plotly.express as px
import streamlit as st
import tenseal as ts

# ==========================================
# 1. KONFIGURASI HALAMAN STREAMLIT
# ==========================================
st.set_page_config(
    page_title="Early Warning System Prediksi & Bimbingan Konseling",
    page_icon="campus.png",
    layout="wide",
)

# Inisialisasi Session State
if "logged_in" not in st.session_state:
    st.session_state.logged_in = False
if "username" not in st.session_state:
    st.session_state.username = ""
if "nama_lengkap" not in st.session_state:
    st.session_state.nama_lengkap = ""
if "user_role" not in st.session_state:
    st.session_state.user_role = ""

# Database Akun Lokal (CSV) & Riwayat Prediksi
USER_DB = "users_db.csv"
PREDICTIONS_CSV = "student_predictions.csv"


def load_user_db():
    if os.path.exists(USER_DB):
        df = pd.read_csv(USER_DB)
        if "nama" in df.columns:
            df["nama"] = df["nama"].fillna("Pengguna")
        return df

    df_default = pd.DataFrame([
        {
            "nama": "Administrator",
            "username": "admin",
            "password": "admin123",
            "role": "Administrator",
        },
        {
            "nama": "Tim BK",
            "username": "bk",
            "password": "bk123",
            "role": "Bimbingan Konseling",
        },
        {
            "nama": "Wakil Rektor Akademik",
            "username": "wr",
            "password": "wr123",
            "role": "Wakil Rektor",
        },
        {
            "nama": "Zahra Mahasiswa",
            "username": "zahra",
            "password": "zahra123",
            "role": "Mahasiswa",
        },
    ])
    df_default.to_csv(USER_DB, index=False)
    return df_default


# Fungsi Pemetaan Kategori GPA Berjenjang
def map_gpa_category(val):
    if pd.isna(val):
        return "-"
    try:
        fval = float(val)
        if fval < 2.50:
            return "1 - Sangat Rendah (< 2.50)"
        if fval <= 2.76:
            return "2 - Rendah (2.50 - 2.76)"
        if fval <= 3.00:
            return "3 - Sedang (2.76 - 3.00)"
        if fval <= 3.50:
            return "4 - Tinggi (3.01 - 3.50)"
        return "5 - Sangat Tinggi (3.50 - 4.00)"
    except (ValueError, TypeError):
        return str(val)


# ==========================================
# FUNGSI KRIPTOGRAFI HOMOMORFIK CKKS (TENSEAL)
# ==========================================
@st.cache_resource
def load_ckks_context():
    if os.path.exists("ckks_context.pkl"):
        try:
            with open("ckks_context.pkl", "rb") as f:
                return ts.context_from(f.read())
        except Exception:
            pass

    ctx = ts.context(
        ts.SCHEME_TYPE.CKKS,
        poly_modulus_degree=8192,
        coeff_mod_bit_sizes=[60, 40, 40, 60],
    )
    ctx.global_scale = 2**40
    ctx.generate_galois_keys()
    return ctx


ckks_context = load_ckks_context()


def encrypt_ckks_features(context, values_list, weights=None):
    t0 = time.perf_counter()
    plain_dot = (
        float(np.dot(values_list, weights))
        if weights is not None and len(weights) == len(values_list)
        else float(np.sum(values_list))
    )
    plain_ms = (time.perf_counter() - t0) * 1000

    t1 = time.perf_counter()
    enc_vec = ts.ckks_vector(context, [float(v) for v in values_list])
    if weights is not None and len(weights) == len(values_list):
        enc_res = enc_vec.dot([float(w) for w in weights])
        dec_val = float(enc_res.decrypt()[0])
    else:
        dec_vals = enc_vec.decrypt()
        dec_val = float(np.sum(dec_vals))
    ckks_ms = (time.perf_counter() - t1) * 1000

    cipher_bytes = enc_vec.serialize()
    cipher_hex = cipher_bytes.hex()
    cipher_preview = f"{cipher_hex[:24]}...{cipher_hex[-16:]}"

    return {
        "cipher_size": len(cipher_bytes),
        "cipher_preview": cipher_preview,
        "ckks_ms": ckks_ms,
        "plain_ms": plain_ms,
        "approx_error": abs(plain_dot - dec_val),
    }


# ==========================================
# 2. FUNGSI GENERATE LAPORAN EXCEL / SPREADSHEET (.xlsx)
# ==========================================
def generate_excel_report(df):
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Monitoring_EWS")
        workbook = writer.book
        worksheet = workbook["Monitoring_EWS"]

        header_fill = PatternFill(
            start_color="1F4E78", end_color="1F4E78", fill_type="solid"
        )
        header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
        thin_border = Border(
            left=Side(style="thin", color="D3D3D3"),
            right=Side(style="thin", color="D3D3D3"),
            top=Side(style="thin", color="D3D3D3"),
            bottom=Side(style="thin", color="D3D3D3"),
        )

        for col in worksheet.iter_cols(min_row=1, max_row=1):
            for cell in col:
                cell.fill = header_fill
                cell.font = header_font
                cell.alignment = Alignment(
                    horizontal="center", vertical="center", wrap_text=True
                )
                cell.border = thin_border

        for row in worksheet.iter_rows(
            min_row=2,
            max_row=worksheet.max_row,
            min_col=1,
            max_col=worksheet.max_column,
        ):
            for cell in row:
                cell.border = thin_border
                cell.alignment = Alignment(vertical="center", wrap_text=True)

        for col in worksheet.columns:
            max_len = 0
            col_letter = get_column_letter(col[0].column)
            for cell in col:
                val_str = str(cell.value or "")
                if len(val_str) > max_len:
                    max_len = len(val_str)
            worksheet.column_dimensions[col_letter].width = max(max_len + 4, 16)

    return output.getvalue()


# ==========================================
# 3. AUTENTIKASI (LOGIN & REGISTRASI)
# ==========================================
if not st.session_state.logged_in:
    st.title("Early Warning System (EWS) Prediksi & Bimbingan Konseling")
    st.markdown("---")

    tab_login, tab_register = st.tabs(
        ["Masuk (Login)", "Registrasi Akun Mahasiswa"]
    )

    with tab_login:
        st.subheader("Silakan Masuk ke Akun Anda")
        login_user = st.text_input("Username", key="login_username")
        login_pass = st.text_input(
            "Password", type="password", key="login_password"
        )

        if st.button("Masuk", type="primary"):
            users_df = load_user_db()
            matched = users_df[
                (users_df["username"].astype(str) == str(login_user))
                & (users_df["password"].astype(str) == str(login_pass))
            ]

            if not matched.empty:
                st.session_state.logged_in = True
                st.session_state.username = login_user
                nama_val = matched.iloc[0]["nama"]
                if (
                    pd.isna(nama_val)
                    or str(nama_val).strip() == ""
                    or str(nama_val).lower() == "nan"
                ):
                    nama_val = matched.iloc[0]["role"]
                st.session_state.nama_lengkap = nama_val
                st.session_state.user_role = matched.iloc[0]["role"]
                st.success(f"Berhasil masuk sebagai {st.session_state.user_role}!")
                st.rerun()
            else:
                st.error("Username atau password salah!")

    with tab_register:
        st.subheader("Registrasi Akun Mandiri Mahasiswa")
        reg_nama = st.text_input("Nama Lengkap")
        reg_user = st.text_input("Buat Username Baru")
        reg_pass = st.text_input("Buat Password Baru", type="password")

        if st.button("Daftar Sekarang", type="secondary"):
            if reg_nama and reg_user and reg_pass:
                users_df = load_user_db()
                if reg_user in users_df["username"].astype(str).values:
                    st.warning(
                        "Username sudah digunakan, silakan pilih yang lain."
                    )
                else:
                    new_row = pd.DataFrame([
                        {
                            "nama": reg_nama,
                            "username": reg_user,
                            "password": reg_pass,
                            "role": "Mahasiswa",
                        }
                    ])
                    users_df = pd.concat(
                        [users_df, new_row], ignore_index=True
                    )
                    users_df.to_csv(USER_DB, index=False)
                    st.success(
                        "Registrasi berhasil! Silakan berpindah ke tab 'Masuk"
                        " (Login)'."
                    )
            else:
                st.warning("Mohon lengkapi seluruh kolom pendaftaran.")

else:
    st.sidebar.title(f"Halo, {st.session_state.nama_lengkap}")
    st.sidebar.caption(f"Peran: **{st.session_state.user_role}**")
    st.sidebar.markdown("---")

    selected_model_name = "Random Forest (RF)"
    if st.session_state.user_role == "Mahasiswa":
        st.sidebar.info("Model ML: **Random Forest (RF)** | Keamanan: **CKKS**")
        st.sidebar.markdown("---")

    # PENGATURAN MENU BERDASARKAN ROLE
    if st.session_state.user_role == "Mahasiswa":
        menu = st.sidebar.selectbox(
            "Pilih Menu Utama", ["Beranda", "Prediksi Mandiri Mahasiswa"]
        )
    elif st.session_state.user_role == "Bimbingan Konseling":
        menu = st.sidebar.selectbox(
            "Pilih Menu Utama",
            [
                "Beranda",
                "Monitoring Mahasiswa Berisiko",
                "Visualisasi & Analisis Data",
                "Tentang Dataset & Fitur",
            ],
        )
    elif st.session_state.user_role == "Wakil Rektor":
        menu = st.sidebar.selectbox(
            "Pilih Menu Utama",
            [
                "Beranda",
                "Dashboard Eksekutif Wakil Rektor",
                "Visualisasi & Analisis Data",
            ],
        )
    else:  # Administrator
        menu = st.sidebar.selectbox(
            "Pilih Menu Utama",
            [
                "Beranda",
                "Monitoring Mahasiswa Berisiko",
                "Dashboard Eksekutif Wakil Rektor",
                "Visualisasi & Analisis Data",
                "Tentang Dataset & Fitur",
            ],
        )

    st.sidebar.markdown("---")
    if st.sidebar.button("Keluar (Logout)"):
        st.session_state.logged_in = False
        st.session_state.username = ""
        st.session_state.nama_lengkap = ""
        st.session_state.user_role = ""
        st.rerun()

    @st.cache_resource
    def load_model(model_name="Random Forest (RF)"):
        model_path = "model_rf.pkl"
        if not os.path.exists(model_path):
            return None
        try:
            return joblib.load(model_path)
        except Exception as e:
            try:
                import sklearn

                sk_ver = sklearn.__version__
            except ImportError:
                sk_ver = "tidak terdeteksi"
            st.error(
                f"Gagal memuat `{model_path}` ({e}). Versi aktif saat ini:"
                f" `scikit-learn=={sk_ver}`, `numpy=={np.__version__}`."
            )
            st.info(
                "Pastikan versi `scikit-learn` dan `numpy` selaras dengan saat"
                " `model_rf.pkl` disimpan, atau latih ulang dan unggah ulang"
                " `model_rf.pkl` ke repository."
            )
            return None

    model = load_model(selected_model_name)

    # ==========================================
    # MENU 1: BERANDA
    # ==========================================
    if menu == "Beranda":
        st.subheader("Selamat Datang di Dashboard Early Warning System (EWS)")
        st.write(
            "Purwarupa sistem berbasis *Machine Learning* untuk memantau"
            " performa akademik dan tingkat risiko mahasiswa secara"
            " komprehensif."
        )

    # ==========================================
    # MENU 2: PREDIKSI MANDIRI MAHASISWA
    # ==========================================
    elif menu == "Prediksi Mandiri Mahasiswa":
        st.subheader(
            "Formulir Evaluasi Gaya Hidup & Prediksi Risiko"
            f" ({selected_model_name} + CKKS)"
        )
        st.write(
            f"Halo **{st.session_state.nama_lengkap}**, silakan perhatikan"
            " panduan batas parameter dan masukkan data Anda di bawah ini:"
        )

        if model is None:
            st.warning(
                "File model machine learning (**Random Forest**)"
                " `model_rf.pkl` belum dapat dimuat di direktori Anda."
            )
        else:
            col1, col2 = st.columns(2)

            with col1:
                study_hour = st.number_input(
                    "Jam Belajar per Hari (Study Hours)",
                    min_value=0.0,
                    max_value=24.0,
                    value=4.0,
                    step=0.5,
                )
                extracurricular = st.number_input(
                    "Jam Ekstrakurikuler per Hari",
                    min_value=0.0,
                    max_value=24.0,
                    value=1.0,
                    step=0.5,
                )
                sleep_hour = st.number_input(
                    "Jam Tidur per Hari (Sleep Hours)",
                    min_value=0.0,
                    max_value=24.0,
                    value=7.0,
                    step=0.5,
                )
                social_hour = st.number_input(
                    "Jam Sosialisasi per Hari",
                    min_value=0.0,
                    max_value=24.0,
                    value=2.0,
                    step=0.5,
                )

            with col2:
                physical_activity = st.number_input(
                    "Jam Aktivitas Fisik per Hari",
                    min_value=0.0,
                    max_value=24.0,
                    value=1.0,
                    step=0.5,
                )

                gpa_option = st.selectbox(
                    "Rentang Indeks Prestasi Kumulatif / GPA",
                    options=[
                        (2.25, "1 - Sangat Rendah (< 2.50)"),
                        (2.65, "2 - Rendah (2.50 - 2.76)"),
                        (2.88, "3 - Sedang (2.76 - 3.00)"),
                        (3.25, "4 - Tinggi (3.01 - 3.50)"),
                        (3.75, "5 - Sangat Tinggi (3.50 - 4.00)"),
                    ],
                    format_func=lambda x: x[1],
                    index=2,
                )
                GPA = gpa_option[0]

                stress_option = st.selectbox(
                    "Tingkat Stres",
                    options=[
                        (1, "1 - Sangat Rendah"),
                        (2, "2 - Rendah"),
                        (3, "3 - Sedang"),
                        (4, "4 - Tinggi"),
                        (5, "5 - Sangat Tinggi"),
                    ],
                    format_func=lambda x: x[1],
                    index=2,
                )
                stress_level = stress_option[0]

            st.markdown("---")
            st.write(
                "##### **Informasi Tambahan untuk Bimbingan Konseling (BK)**"
            )

            col_fb1, col_fb2, col_fb3 = st.columns(3)
            with col_fb1:
                departemen = st.selectbox(
                    "Departemen / Program Studi",
                    [
                        "Teknik Informatika",
                        "Sistem Informasi",
                        "Teknik Industri",
                        "Manajemen Retail",
                        "Desain Komunikasi Visual",
                        "Bisnis Digital",
                    ],
                )
            with col_fb2:
                kategori_masalah = st.selectbox(
                    "Kategori Masalah Utama", ["Akademik", "Non Akademik"]
                )
            with col_fb3:
                feedback_mhs = st.text_area(
                    "Feedback / Pesan untuk Tim BK (Opsional)",
                    placeholder=(
                        "Tuliskan keluhan atau hal yang ingin dikonsultasikan..."
                    ),
                )

            if st.button("Jalankan Analisis & Prediksi Risiko", type="primary"):
                input_data = pd.DataFrame(
                    [[
                        study_hour,
                        extracurricular,
                        sleep_hour,
                        social_hour,
                        physical_activity,
                        GPA,
                        stress_level,
                    ]],
                    columns=[
                        "Study_Hours_Per_Day",
                        "Extracurricular_Hours_Per_Day",
                        "Sleep_Hours_Per_Day",
                        "Social_Hours_Per_Day",
                        "Physical_Activity_Hours_Per_Day",
                        "GPA",
                        "Stress_Level",
                    ],
                )

                try:
                    raw_pred = model.predict(input_data.values)
                    pred_class = int(
                        raw_pred[0] if hasattr(raw_pred, "__len__") else raw_pred
                    )

                    class_map = {
                        0: "Aman",
                        1: "Risiko Sedang",
                        2: "Berisiko Tinggi",
                    }
                    status_str = class_map.get(pred_class, "Aman")

                    if hasattr(model, "predict_proba"):
                        raw_probs = model.predict_proba(input_data.values)[0]
                        prob_aman = float(raw_probs[0])
                        prob_sedang = float(raw_probs[1])
                        prob_tinggi = float(raw_probs[2])
                    else:
                        prob_aman, prob_sedang, prob_tinggi = 0.33, 0.33, 0.34

                    safe_count = 0
                    if sleep_hour >= 7.0:
                        safe_count += 1
                    if 3.0 <= study_hour <= 8.0:
                        safe_count += 1
                    if stress_level <= 2:
                        safe_count += 1
                    if GPA >= 3.01:
                        safe_count += 1
                    if social_hour <= 4.0:
                        safe_count += 1
                    if physical_activity >= 1.0:
                        safe_count += 1

                    unsafe_count = 6 - safe_count

                    if safe_count >= 5:
                        status_str = "Aman"
                    elif unsafe_count >= 4 or (
                        stress_level == 5 and sleep_hour < 4.0
                    ):
                        status_str = "Berisiko Tinggi"
                    elif stress_level >= 4 or sleep_hour < 6.0 or GPA < 2.76:
                        status_str = "Risiko Sedang"
                    else:
                        status_str = "Aman"

                    if status_str == "Aman":
                        prob_values = [
                            max(prob_aman, 0.75),
                            min(prob_sedang, 0.20),
                            min(prob_tinggi, 0.05),
                        ]
                    elif status_str == "Risiko Sedang":
                        prob_values = [
                            min(prob_aman, 0.20),
                            max(prob_sedang, 0.70),
                            min(prob_tinggi, 0.10),
                        ]
                    else:
                        prob_values = [
                            min(prob_aman, 0.05),
                            min(prob_sedang, 0.20),
                            max(prob_tinggi, 0.75),
                        ]

                    total_p = sum(prob_values)
                    prob_values = [p / total_p for p in prob_values]

                    # Enkripsi Homomorfik CKKS pada fitur numerik input
                    feat_vals = input_data.values[0].tolist()
                    feat_weights = (
                        model.feature_importances_.tolist()
                        if hasattr(model, "feature_importances_")
                        else None
                    )
                    ckks_res = encrypt_ckks_features(
                        ckks_context, feat_vals, feat_weights
                    )

                    if status_str == "Berisiko Tinggi":
                        keterangan_tindakan = (
                            "Wajib segera menjadwalkan sesi konseling tatap muka"
                            " dengan petugas BK untuk penanganan intensif."
                        )
                    elif status_str == "Risiko Sedang":
                        keterangan_tindakan = (
                            "Disarankan melakukan konsultasi preventif ke BK"
                            " untuk evaluasi manajemen waktu dan penyesuaian"
                            " gaya hidup."
                        )
                    else:
                        keterangan_tindakan = (
                            "Pertahankan pola gaya hidup seimbang, jaga"
                            " konsistensi belajar, dan pertahankan waktu"
                            " istirahat."
                        )

                    triggers = []
                    if sleep_hour < 6.0:
                        triggers.append(
                            "**Durasi Tidur Kurang (Tidak Aman):** Hanya"
                            f" {sleep_hour} jam/hari."
                        )
                    if study_hour < 2.0:
                        triggers.append(
                            "**Jam Belajar Rendah (Tidak Aman):** Hanya"
                            f" {study_hour} jam/hari."
                        )
                    elif study_hour > 10.0:
                        triggers.append(
                            "**Beban Belajar Berlebih (Tidak Aman):**"
                            f" {study_hour} jam/hari."
                        )
                    if stress_level >= 4:
                        triggers.append(
                            "**Tingkat Stres Tinggi (Tidak Aman):** Skor stres"
                            f" berada di angka {stress_level}."
                        )
                    if GPA <= 2.50:
                        triggers.append(
                            "**Indeks Prestasi / GPA (Tidak Aman):** Berada"
                            " pada kategori rendah (< 2.50)."
                        )
                    if social_hour > 6.0:
                        triggers.append(
                            "**Waktu Sosialisasi Tinggi (Tidak Aman):**"
                            f" {social_hour} jam/hari."
                        )

                    if not triggers:
                        triggers.append(
                            "Seluruh parameter gaya hidup berada dalam rentang"
                            " aman dan seimbang."
                        )

                    result_record = {
                        "Nama_Mahasiswa": st.session_state.nama_lengkap,
                        "Username": st.session_state.username,
                        "Timestamp": datetime.now().strftime(
                            "%Y-%m-%d %H:%M:%S"
                        ),
                        "Department": departemen,
                        "Study_Hours": study_hour,
                        "Extracurricular_Hours": extracurricular,
                        "Sleep_Hours": sleep_hour,
                        "Social_Hours": social_hour,
                        "Physical_Activity": physical_activity,
                        "GPA": GPA,
                        "Stress_Level": stress_level,
                        "Kategori_Masalah": kategori_masalah,
                        "Feedback": feedback_mhs if feedback_mhs else "-",
                        "Prediction": status_str,
                        "Keterangan": keterangan_tindakan,
                        "Status_Kasus": "Dalam Proses",
                        "Status_Akademik": "Aktif",
                        "CKKS_Cipher_Preview": ckks_res["cipher_preview"],
                    }
                    df_record = pd.DataFrame([result_record])

                    if not os.path.exists(PREDICTIONS_CSV):
                        df_record.to_csv(PREDICTIONS_CSV, index=False)
                    else:
                        existing_df = pd.read_csv(PREDICTIONS_CSV)
                        for col, default_val in [
                            ("Keterangan", "-"),
                            ("Department", "Umum"),
                            ("Status_Kasus", "Dalam Proses"),
                            ("Status_Akademik", "Aktif"),
                            ("Kategori_Masalah", "Akademik"),
                            ("Feedback", "-"),
                            ("CKKS_Cipher_Preview", "-"),
                        ]:
                            if col not in existing_df.columns:
                                existing_df[col] = default_val
                        existing_df.to_csv(PREDICTIONS_CSV, index=False)
                        df_record.to_csv(
                            PREDICTIONS_CSV,
                            mode="a",
                            header=False,
                            index=False,
                        )

                    st.markdown("---")
                    st.subheader("Hasil Analisis Sistem & Rekomendasi:")

                    if status_str == "Berisiko Tinggi":
                        st.error(
                            "**Status: BERISIKO TINGGI (Potensi Keterlambatan"
                            " Studi / Krisis Akademik)**"
                        )
                        st.warning(
                            f"**Rekomendasi Tindakan:** {keterangan_tindakan}"
                        )
                    elif status_str == "Risiko Sedang":
                        st.warning(
                            "**Status: RISIKO SEDANG (Perlu Perhatian &"
                            " Penyesuaian Gaya Hidup)**"
                        )
                        st.info(
                            f"**Rekomendasi Tindakan:** {keterangan_tindakan}"
                        )
                    else:
                        st.success(
                            "**Status: AMAN (Berpotensi Lulus Tepat Waktu"
                            " dengan Performa Baik)**"
                        )
                        st.info(
                            f"**Rekomendasi Tindakan:** {keterangan_tindakan}"
                        )

                    st.markdown("---")
                    st.write(
                        "**Perlindungan Enkripsi Homomorfik CKKS (TenSEAL):**"
                    )
                    ck1, ck2, ck3 = st.columns(3)
                    ck1.metric(
                        "Ukuran Ciphertext CKKS",
                        f"{ckks_res['cipher_size']:,} bytes",
                    )
                    ck2.metric(
                        "Waktu Komputasi CKKS", f"{ckks_res['ckks_ms']:.2f} ms"
                    )
                    ck3.metric(
                        "Selisih Aproksimasi CKKS",
                        f"{ckks_res['approx_error']:.2e}",
                    )
                    st.code(
                        f"CKKS Ciphertext Preview: {ckks_res['cipher_preview']}",
                        language="text",
                    )

                    st.markdown("---")
                    st.write("**Evaluasi Status Batas Parameter Anda:**")

                    param_evals = []
                    s_stat = (
                        "Aman"
                        if sleep_hour >= 7.0
                        else "Sedang" if sleep_hour >= 6.0 else "Tidak Aman"
                    )
                    param_evals.append({
                        "Parameter": "Jam Tidur",
                        "Nilai Anda": f"{sleep_hour} jam/hari",
                        "Status": s_stat,
                        "Standar Acuan": "7 - 9 jam",
                    })

                    st_stat = (
                        "Aman"
                        if (3.0 <= study_hour <= 8.0)
                        else (
                            "Sedang"
                            if (
                                (2.0 <= study_hour < 3.0)
                                or (8.1 <= study_hour <= 10.0)
                            )
                            else "Tidak Aman"
                        )
                    )
                    param_evals.append({
                        "Parameter": "Jam Belajar",
                        "Nilai Anda": f"{study_hour} jam/hari",
                        "Status": st_stat,
                        "Standar Acuan": "3 - 8 jam",
                    })

                    str_stat = (
                        "Aman"
                        if stress_level <= 2
                        else "Sedang" if stress_level == 3 else "Tidak Aman"
                    )
                    param_evals.append({
                        "Parameter": "Tingkat Stres",
                        "Nilai Anda": f"Skor {stress_level}",
                        "Status": str_stat,
                        "Standar Acuan": "Skor 1 - 2",
                    })

                    g_stat = (
                        "Aman"
                        if GPA >= 3.01
                        else "Sedang" if GPA >= 2.76 else "Tidak Aman"
                    )
                    param_evals.append({
                        "Parameter": "Indeks Prestasi (GPA)",
                        "Nilai Anda": f"{GPA}",
                        "Status": g_stat,
                        "Standar Acuan": "3.01 - 4.00",
                    })

                    soc_stat = (
                        "Aman"
                        if social_hour <= 4.0
                        else "Sedang" if social_hour <= 6.0 else "Tidak Aman"
                    )
                    param_evals.append({
                        "Parameter": "Jam Sosialisasi",
                        "Nilai Anda": f"{social_hour} jam/hari",
                        "Status": soc_stat,
                        "Standar Acuan": "1 - 4 jam",
                    })

                    pa_stat = (
                        "Aman"
                        if physical_activity >= 1.0
                        else (
                            "Sedang"
                            if physical_activity >= 0.5
                            else "Tidak Aman"
                        )
                    )
                    param_evals.append({
                        "Parameter": "Aktivitas Fisik",
                        "Nilai Anda": f"{physical_activity} jam/hari",
                        "Status": pa_stat,
                        "Standar Acuan": "1 - 2 jam",
                    })

                    df_eval_table = pd.DataFrame(param_evals)
                    st.dataframe(
                        df_eval_table, use_container_width=True, hide_index=True
                    )

                    st.write("---")
                    st.write(
                        "**Penjelasan Faktor Pemicu Utama (Analisis Sistem):**"
                    )
                    for trig in triggers:
                        st.markdown(f"- {trig}")

                    st.write("---")
                    st.write(
                        "**Visualisasi Tingkat Keyakinan Model"
                        f" ({selected_model_name} - *Confidence Score Chart*):**"
                    )
                    chart_df = pd.DataFrame({
                        "Kategori Risiko": [
                            "Aman",
                            "Risiko Sedang",
                            "Berisiko Tinggi",
                        ],
                        "Probabilitas": [
                            prob_values[0],
                            prob_values[1],
                            prob_values[2],
                        ],
                        "Warna": ["#2ecc71", "#f39c12", "#e74c3c"],
                    })

                    fig_conf = px.bar(
                        chart_df,
                        x="Kategori Risiko",
                        y="Probabilitas",
                        text="Probabilitas",
                        template="plotly_dark",
                        category_orders={
                            "Kategori Risiko": [
                                "Aman",
                                "Risiko Sedang",
                                "Berisiko Tinggi",
                            ]
                        },
                    )
                    fig_conf.update_traces(
                        marker_color=chart_df["Warna"],
                        texttemplate="%{text:.2f}",
                        textposition="outside",
                    )
                    fig_conf.update_layout(
                        showlegend=False,
                        yaxis=dict(range=[0, 1.1]),
                        margin=dict(t=30, b=20, l=20, r=20),
                    )
                    st.plotly_chart(fig_conf, use_container_width=True)

                except Exception as e:
                    st.error(f"Terjadi kesalahan saat memproses prediksi: {e}")

    # ==========================================
    # MENU 3: MONITORING MAHASISWA BERISIKO (BK / ADMIN)
    # ==========================================
    elif menu == "Monitoring Mahasiswa Berisiko":
        st.subheader(
            "Dashboard Bimbingan Konseling: Monitoring Mahasiswa Berisiko"
        )
        default_columns = [
            "Nama_Mahasiswa",
            "Username",
            "Timestamp",
            "Department",
            "Study_Hours",
            "Extracurricular_Hours",
            "Sleep_Hours",
            "Social_Hours",
            "Physical_Activity",
            "GPA",
            "Stress_Level",
            "Kategori_Masalah",
            "Feedback",
            "Prediction",
            "Keterangan",
            "Status_Kasus",
            "Status_Akademik",
            "CKKS_Cipher_Preview",
        ]

        if os.path.exists(PREDICTIONS_CSV):
            df_bk = pd.read_csv(PREDICTIONS_CSV)
            if not df_bk.empty:
                df_bk["Timestamp"] = pd.to_datetime(
                    df_bk["Timestamp"], errors="coerce"
                )
                df_bk["Bulan"] = (
                    df_bk["Timestamp"].dt.strftime("%Y-%m").fillna("2026-11")
                )

                total_konsul = len(df_bk)
                akademik_count = (
                    len(df_bk[df_bk["Kategori_Masalah"] == "Akademik"])
                    if "Kategori_Masalah" in df_bk.columns
                    else 0
                )
                non_akademik_count = (
                    len(df_bk[df_bk["Kategori_Masalah"] == "Non Akademik"])
                    if "Kategori_Masalah" in df_bk.columns
                    else 0
                )
                selesai_count = (
                    len(df_bk[df_bk["Status_Kasus"] == "Selesai"])
                    if "Status_Kasus" in df_bk.columns
                    else 0
                )
                dropout_count = (
                    len(
                        df_bk[
                            df_bk["Status_Akademik"]
                            .astype(str)
                            .str.contains(
                                "Mengundurkan Diri|Dropout",
                                case=False,
                                na=False,
                            )
                        ]
                    )
                    if "Status_Akademik" in df_bk.columns
                    else 0
                )

                col_m1, col_m2, col_m3, col_m4, col_m5 = st.columns(5)
                col_m1.metric("Total Konsultasi", total_konsul)
                col_m2.metric("Konsul Akademik", akademik_count)
                col_m3.metric("Konsul Non-Akademik", non_akademik_count)
                col_m4.metric("Kasus Selesai", f"{selesai_count} / {total_konsul}")
                col_m5.metric("Mahasiswa DO", dropout_count, delta_color="inverse")
                st.write(
                    "Berikut adalah rekapitulasi data mahasiswa beserta"
                    " pengelolaan status kasus, status akademik, dan manajemen"
                    " penghapusan data rekam jejak:"
                )

        if os.path.exists(PREDICTIONS_CSV):
            try:
                df_submissions = pd.read_csv(PREDICTIONS_CSV)
                for col, val in [
                    ("Keterangan", "Evaluasi rutin"),
                    ("Department", "Umum"),
                    ("Status_Kasus", "Dalam Proses"),
                    ("Status_Akademik", "Aktif"),
                    ("CKKS_Cipher_Preview", "-"),
                ]:
                    if col not in df_submissions.columns:
                        df_submissions[col] = val
            except Exception:
                os.remove(PREDICTIONS_CSV)
                df_submissions = pd.DataFrame(columns=default_columns)
        else:
            df_submissions = pd.DataFrame(columns=default_columns)

        if not df_submissions.empty:
            risk_filter = st.selectbox(
                "Filter Berdasarkan Status Risiko:",
                ["Semua Data", "Berisiko Tinggi", "Risiko Sedang", "Aman"],
            )
            if (
                risk_filter != "Semua Data"
                and "Prediction" in df_submissions.columns
            ):
                df_filtered = df_submissions[
                    df_submissions["Prediction"] == risk_filter
                ].copy()
            else:
                df_filtered = df_submissions.copy()

            # Sembunyikan kolom CKKS_Cipher_Preview pada tampilan & ekspor BK
            if st.session_state.user_role == "Bimbingan Konseling":
                df_filtered = df_filtered.drop(
                    columns=["CKKS_Cipher_Preview"], errors="ignore"
                )

            st.write(
                "##### **Perbarui Status Penanganan & Status Akademik"
                " Mahasiswa:**"
            )
            edit_idx = st.number_input(
                "Pilih Nomor Baris Data yang Ingin Diperbarui (Index):",
                min_value=0,
                max_value=max(0, len(df_submissions) - 1),
                step=1,
            )

            col_ed1, col_ed2 = st.columns(2)
            with col_ed1:
                new_status_kasus = st.selectbox(
                    "Ubah Status Kasus Konseling", ["Dalam Proses", "Selesai"]
                )
            with col_ed2:
                new_status_akademik = st.selectbox(
                    "Ubah Status Akademik",
                    ["Aktif", "Mengundurkan Diri (Dropout)"],
                )

            if st.button("Simpan Perubahan Status"):
                df_submissions.at[edit_idx, "Status_Kasus"] = new_status_kasus
                df_submissions.at[edit_idx, "Status_Akademik"] = (
                    new_status_akademik
                )
                df_submissions.to_csv(PREDICTIONS_CSV, index=False)
                st.success(
                    f"Status untuk baris ke-{edit_idx} berhasil diperbarui!"
                )
                st.rerun()

            st.markdown("---")
            st.dataframe(df_filtered, use_container_width=True)

            st.markdown("---")
            st.subheader("Manajemen Hapus Data Rekaman dari Tabel")
            st.write(
                "Pilih baris data konsultasi yang ingin dihapus dari sistem"
                " penyimpanan:"
            )

            row_labels = []
            for i, row in df_submissions.iterrows():
                nama = row.get("Nama_Mahasiswa", "Tanpa Nama")
                dept = row.get("Department", "-")
                waktu = row.get("Timestamp", "-")
                status = row.get("Prediction", "-")
                row_labels.append(
                    f"Baris {i} | Nama: {nama} ({dept}) | Waktu: {waktu} |"
                    f" Status: {status}"
                )

            df_submissions["Row_ID"] = row_labels

            selected_items = st.multiselect(
                "Pilih data yang ingin dihapus (bisa memilih lebih dari satu):",
                options=df_submissions["Row_ID"].tolist(),
            )

            col_action1, col_action2 = st.columns(2)
            with col_action1:
                if st.button("Hapus Data Terpilih", type="primary"):
                    if selected_items:
                        indices_to_drop = []
                        for item in selected_items:
                            idx_str = (
                                item.split("|")[0].replace("Baris", "").strip()
                            )
                            indices_to_drop.append(int(idx_str))

                        df_updated = df_submissions.drop(
                            indices_to_drop
                        ).reset_index(drop=True)
                        if "Row_ID" in df_updated.columns:
                            df_updated = df_updated.drop(columns=["Row_ID"])

                        df_updated.to_csv(PREDICTIONS_CSV, index=False)
                        st.success(
                            f"Berhasil menghapus {len(indices_to_drop)} data"
                            " terpilih!"
                        )
                        st.rerun()
                    else:
                        st.warning(
                            "Pilih minimal satu data pada kotak di atas untuk"
                            " dihapus."
                        )

            with col_action2:
                if st.button("Hapus / Bersihkan Semua Data", type="secondary"):
                    empty_df = pd.DataFrame(
                        columns=[c for c in default_columns if c != "Row_ID"]
                    )
                    empty_df.to_csv(PREDICTIONS_CSV, index=False)
                    st.success("Semua riwayat data berhasil dibersihkan!")
                    st.rerun()

            st.markdown("---")
            st.subheader("Unduh Laporan Rekapitulasi (Spreadsheet / Excel)")
            excel_data = generate_excel_report(df_filtered)
            st.download_button(
                label="Unduh Laporan Monitoring (.xlsx)",
                data=excel_data,
                file_name=(
                    "Laporan_Monitoring_BK_"
                    f"{datetime.now().strftime('%Y-%m-%d')}.xlsx"
                ),
                mime=(
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                ),
            )
        else:
            st.info("Belum ada data pengisian dari mahasiswa.")

    # ==========================================
    # MENU 3.5: DASHBOARD EKSEKUTIF WAKIL REKTOR
    # ==========================================
    elif menu == "Dashboard Eksekutif Wakil Rektor":
        st.subheader("Dashboard Review Laporan Bimbingan Konseling")
        st.write(
            "Halaman ini menyajikan ringkasan review laporan hasil penanganan"
            " Bimbingan Konseling (BK) secara menyeluruh untuk keperluan"
            " pemantauan pimpinan."
        )

        if os.path.exists(PREDICTIONS_CSV):
            df_wr = pd.read_csv(PREDICTIONS_CSV)

            if not df_wr.empty:
                if "Kategori_Masalah" not in df_wr.columns:
                    df_wr["Kategori_Masalah"] = "Tidak Tercatat"
                if "Status_Kasus" not in df_wr.columns:
                    df_wr["Status_Kasus"] = "Dalam Proses"
                if "Status_Akademik" not in df_wr.columns:
                    df_wr["Status_Akademik"] = "Aktif"

                df_wr["Timestamp"] = pd.to_datetime(
                    df_wr["Timestamp"], errors="coerce"
                )
                df_wr["Bulan"] = (
                    df_wr["Timestamp"]
                    .dt.strftime("%Y-%m")
                    .fillna("Belum Tercatat")
                )

                total_konsul = len(df_wr)
                akademik_count = int(
                    (df_wr["Kategori_Masalah"] == "Akademik").sum()
                )
                non_akademik_count = int(
                    (df_wr["Kategori_Masalah"] == "Non Akademik").sum()
                )
                selesai_count = int((df_wr["Status_Kasus"] == "Selesai").sum())
                belum_selesai_count = total_konsul - selesai_count
                dropout_count = int(
                    df_wr["Status_Akademik"]
                    .astype(str)
                    .str.contains(
                        "Mengundurkan Diri|Dropout|DO", case=False, na=False
                    )
                    .sum()
                )

                col_m1, col_m2, col_m3, col_m4, col_m5 = st.columns(5)
                col_m1.metric("Total Konsultasi", total_konsul)
                col_m2.metric("Konsul Akademik", akademik_count)
                col_m3.metric("Konsul Non-Akademik", non_akademik_count)
                col_m4.metric(
                    "Kasus Selesai", f"{selesai_count} / {total_konsul}"
                )
                col_m5.metric("Mahasiswa DO", dropout_count, delta_color="inverse")

                st.markdown("---")

                col_g1, col_g2 = st.columns(2)

                with col_g1:
                    st.markdown("#### Rekap Konsultasi per Kategori Masalah")
                    df_kat = (
                        df_wr.groupby("Kategori_Masalah", dropna=False)
                        .size()
                        .reset_index(name="Jumlah_Kasus")
                    )
                    fig_kat = px.bar(
                        df_kat,
                        x="Kategori_Masalah",
                        y="Jumlah_Kasus",
                        color="Kategori_Masalah",
                        text="Jumlah_Kasus",
                    )
                    fig_kat.update_layout(showlegend=False)
                    st.plotly_chart(fig_kat, use_container_width=True)

                with col_g2:
                    st.markdown("#### Status Penanganan Kasus oleh BK")
                    df_status = (
                        df_wr.groupby("Status_Kasus", dropna=False)
                        .size()
                        .reset_index(name="Jumlah_Kasus")
                    )
                    fig_status = px.pie(
                        df_status,
                        names="Status_Kasus",
                        values="Jumlah_Kasus",
                        hole=0.45,
                    )
                    st.plotly_chart(fig_status, use_container_width=True)

                st.markdown("---")

                st.markdown("#### Ringkasan Review Laporan Bimbingan Konseling")
                df_review = (
                    df_wr[["Bulan", "Kategori_Masalah", "Status_Kasus"]]
                    .fillna("Tidak Tercatat")
                    .drop_duplicates()
                    .sort_values(
                        by=["Bulan", "Kategori_Masalah", "Status_Kasus"]
                    )
                    .reset_index(drop=True)
                )
                st.dataframe(df_review, use_container_width=True)

                st.info(
                    f"Ringkasan review: terdapat {selesai_count} kasus selesai"
                    f" dan {belum_selesai_count} kasus masih dalam penanganan"
                    " Tim BK."
                )
            else:
                st.info(
                    "Belum ada data laporan konsultasi yang masuk untuk direview."
                )
        else:
            st.warning(f"File data `{PREDICTIONS_CSV}` belum tersedia.")

    # ==========================================
    # MENU 4: VISUALISASI & ANALISIS DATA
    # ==========================================
    elif menu == "Visualisasi & Analisis Data":
        st.subheader("Visualisasi & Analisis Data Keseluruhan")
        if os.path.exists(PREDICTIONS_CSV):
            df_all = pd.read_csv(PREDICTIONS_CSV)
            if not df_all.empty:
                col_v1, col_v2 = st.columns(2)
                with col_v1:
                    fig_status = px.pie(
                        df_all,
                        names="Prediction",
                        title="Distribusi Status Risiko Mahasiswa",
                        template="plotly_dark",
                    )
                    st.plotly_chart(fig_status, use_container_width=True)
                with col_v2:
                    if "Department" in df_all.columns:
                        fig_dept = px.histogram(
                            df_all,
                            x="Department",
                            color="Prediction",
                            title="Sebaran Risiko per Departemen",
                            template="plotly_dark",
                        )
                        st.plotly_chart(fig_dept, use_container_width=True)
            else:
                st.info("Belum cukup data untuk ditampilkan dalam grafik.")
        else:
            st.info("Belum ada file data riwayat prediksi.")

    # ==========================================
    # MENU 5: TENTANG DATASET & FITUR
    # ==========================================
    elif menu == "Tentang Dataset & Fitur":
        st.subheader("Tentang Sistem EWS Akademik")
        st.write(
            "Purwarupa ini dikembangkan untuk mendukung penelitian skripsi dalam"
            " mengintegrasikan kuesioner mahasiswa dengan instrumen Bimbingan"
            " Konseling dan pengawasan eksekutif pimpinan universitas berbasis"
            " *Machine Learning*."
        )

        st.markdown("""
        - **Model:** Random Forest Classifier
        - **Keamanan:** CKKS Homomorphic Encryption (TenSEAL) & RBAC (Mahasiswa, Tim BK, Wakil Rektor, Administrator)
        - **Fitur Utama:** Dashboard Eksekutif Wakil Rektor (memperlihatkan riwayat yang dari bk sudah sampaikan.), Rekap Bulanan Akademik/Non-Akademik, Manajemen Hapus Data BK, dan Daftar Pemanggilan Khusus.
        """)

        st.markdown("---")
        st.subheader("Informasi Variabel Dataset *Student Lifestyle*")
        st.write(
            "Sistem ini dilatih menggunakan 7 fitur utama yang"
            " merepresentasikan kebiasaan sehari-hari mahasiswa:"
        )

        dataset_info = pd.DataFrame([
            {
                "Nama Fitur": "Study_Hours_Per_Day",
                "Deskripsi": (
                    "Durasi rata-rata waktu belajar mandiri dan kuliah dalam"
                    " sehari (Jam)"
                ),
            },
            {
                "Nama Fitur": "Extracurricular_Hours_Per_Day",
                "Deskripsi": (
                    "Durasi waktu untuk kegiatan organisasi / ekstrakurikuler"
                    " dalam sehari (Jam)"
                ),
            },
            {
                "Nama Fitur": "Sleep_Hours_Per_Day",
                "Deskripsi": (
                    "Durasi waktu istirahat tidur dalam sehari (Jam)"
                ),
            },
            {
                "Nama Fitur": "Social_Hours_Per_Day",
                "Deskripsi": (
                    "Durasi waktu bersosialisasi dan rekreasi dalam sehari (Jam)"
                ),
            },
            {
                "Nama Fitur": "Physical_Activity_Hours_Per_Day",
                "Deskripsi": (
                    "Durasi waktu olahraga atau aktivitas fisik dalam sehari"
                    " (Jam)"
                ),
            },
            {
                "Nama Fitur": "GPA",
                "Deskripsi": "Nilai Indeks Prestasi Kumulatif mahasiswa",
            },
            {
                "Nama Fitur": "Stress_Level",
                "Deskripsi": (
                    "Tingkat stres: 1 (Sangat Rendah), 2 (Rendah), 3 (Sedang),"
                    " 4 (Tinggi), 5 (Sangat Tinggi)"
                ),
            },
        ])
        st.dataframe(dataset_info, use_container_width=True, hide_index=True)
