from typing import Optional

SUBJECTS = [
    {"name": "Toán Rời Rạc Và Ứng Dụng", "slug": "mth254", "icon": "fa-solid fa-calculator", "group": "Toán", "desc": "Logic, tập hợp, đồ thị, tổ hợp"},
    {"name": "Kinh Tế Chính Trị Mác-Lênin", "slug": "pos151", "icon": "fa-solid fa-scroll", "group": "Đại cương", "desc": "Học thuyết kinh tế chính trị"},
    {"name": "Tư Tưởng Hồ Chí Minh", "slug": "pos361", "icon": "fa-solid fa-brain", "group": "Đại cương", "desc": "Hệ thống tư tưởng HCM"},
    {"name": "Xử Lí Tín Hiệu Số", "slug": "ee304", "icon": "fa-solid fa-chart-line", "group": "Kỹ thuật", "desc": "DSP, biến đổi Fourier, FIR/IIR"},
    {"name": "Probability Theory & Statistical Inference", "slug": "sta285", "icon": "fa-solid fa-chart-area", "group": "Toán", "desc": "Xác suất, quá trình ngẫu nhiên"},
    {"name": "Linear Algebra for Data Science", "slug": "mth383", "icon": "fa-solid fa-divide", "group": "Toán", "desc": "Đại số tuyến tính cho DS"},
    {"name": "Cơ Sở Dữ Liệu", "slug": "is301", "icon": "fa-solid fa-database", "group": "Tin học", "desc": "ER, SQL, chuẩn hoá"},
    {"name": "Hệ Điều Hành Linux", "slug": "cs226", "icon": "fa-brands fa-linux", "group": "Tin học", "desc": "Shell, quản trị Linux"},
    {"name": "Cấu Trúc Dữ Liệu Và Giải Thuật", "slug": "cs316", "icon": "fa-solid fa-sitemap", "group": "Tin học", "desc": "DSA: stack, queue, tree, graph"},
    {"name": "Triết Học Mác - Lênin", "slug": "phi150", "icon": "fa-solid fa-university", "group": "Đại cương", "desc": "Triết học Mác - Lênin"},
    {"name": "Nền tảng hệ thống máy tính", "slug": "cr250", "icon": "fa-solid fa-microchip", "group": "Tin học", "desc": "Kiến trúc máy tính"},
    {"name": "Lập trình ứng dụng NET", "slug": "cs464", "icon": "fa-brands fa-windows", "group": "Tin học", "desc": "C#, .NET, WinForms/WPF"},
    {"name": "Phân tích và thiết kế hệ thống", "slug": "cs303", "icon": "fa-solid fa-diagram-project", "group": "Tin học", "desc": "UML, OOAD"},
    {"name": "Perl & Python", "slug": "cs466", "icon": "fa-brands fa-python", "group": "Tin học", "desc": "Scripting language"},
    {"name": "Hệ Quản Trị Cơ Sở Dữ Liệu", "slug": "is401", "icon": "fa-solid fa-server", "group": "Tin học", "desc": "DBMS, truy vấn, tối ưu"},
    {"name": "Lịch Sử Đảng Cộng Sản Việt Nam", "slug": "his362", "icon": "fa-solid fa-landmark", "group": "Đại cương", "desc": "Lịch sử Đảng CSVN"},
    {"name": "Mạng Máy Tính", "slug": "cs252", "icon": "fa-solid fa-network-wired", "group": "Tin học", "desc": "TCP/IP, mô hình OSI"},
    {"name": "Công Nghệ Phần Mềm", "slug": "cs403", "icon": "fa-solid fa-laptop-code", "group": "Tin học", "desc": "SDLC, đặc tả, kiểm thử"},
    {"name": "Deep Learning Cơ Bản", "slug": "ds371", "icon": "fa-solid fa-robot", "group": "Tin học", "desc": "Perceptron, CNN, RNN, LSTM"},
    {"name": "Anh Văn Chuyên Ngành Cho Công Nghệ Thông Tin", "slug": "eng337", "icon": "fa-solid fa-pen-fancy", "group": "Ngoại ngữ", "desc": "Viết kỹ thuật, CV, thư xin việc"},
    {"name": "Kỹ thuật thương mại điện tử", "slug": "is385", "icon": "fa-solid fa-store", "group": "Kinh tế", "desc": "HTML, web, thương mại điện tử"},
    {"name": "Trí Tuệ Nhân Tạo (Biểu diễn và giải thuật)", "slug": "cs417", "icon": "fa-solid fa-robot", "group": "Tin học", "desc": "Biểu diễn và giải thuật"},
    {"name": "Công cụ & Phương pháp quản lý - thiết kế (Phần mềm)", "slug": "cs434", "icon": "fa-solid fa-screwdriver-wrench", "group": "Tin học", "desc": "UML, OOAD"},
    {"name": "Phân tích & Thiết kế hướng đối tượng", "slug": "cs353", "icon": "fa-solid fa-diagram-project", "group": "Tin học", "desc": "UML, OOAD"},
    {"name": "Trí tuệ nhân tạo nâng cao", "slug": "cs467", "icon": "fa-solid fa-robot", "group": "Tin học", "desc": "Trí tuệ nhân tạo nâng cao"},
    {"name": "Robotics", "slug": "ee440", "icon": "fa-solid fa-gears", "group": "Kỹ thuật", "desc": "Robotics"},
    {"name": "Hệ phân tán J2EE NET", "slug": "cs420", "icon": "fa-solid fa-network-wired", "group": "Tin học", "desc": "Hệ phân tán J2EE NET"},
]

_SUBJECTS_BY_SLUG = {subject["slug"]: subject for subject in SUBJECTS}


def get_subject(slug: Optional[str]) -> Optional[dict]:
    return _SUBJECTS_BY_SLUG.get(slug or "")
