from flask import Flask, request, render_template_string, send_from_directory, jsonify
import os

app = Flask(__name__)

UPLOAD_FOLDER = r'C:\Users\VoiD\Desktop\Share'
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER

def allowed_file(filename):
    return True  # Allow all file extensions

UPLOAD_HTML = '''
<!doctype html>
<html lang="fa">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>بارگذاری فایل</title>
    <link rel="stylesheet" href="{{ url_for('static', filename='style.css') }}">
    <style>
        .progressWrapper { margin: 10px 0; }
        .progressBar {
            width: 0%;
            height: 20px;
            background-color: #4caf50;
        }
        .progressContainer {
            width: 100%;
            background-color: #ddd;
            border-radius: 5px;
            margin-top: 5px;
        }
    </style>
</head>
<body>
    <div class="header">
        <span class="hashtag">#UnKnOwN</span>
    </div>
    <div class="telegram-id">
        <a href="https://t.me/Em_pty" target="_blank">T.me/Em_pty</a>
    </div>
    <div class="container">
        <h1>فایل‌های خود را انتخاب کنید</h1>
        <form id="uploadForm" action="" method="post" enctype="multipart/form-data">
            <input type="file" name="file" id="fileInput" multiple>
            <button type="submit" id="uploadButton">آپلود</button>
        </form>
        <div id="fileInfo" style="display: none;">
            <p id="fileName"></p>
            <p id="fileSize"></p>
        </div>
        <div id="status">{{ status }}</div>
        <div id="progressArea"></div>
        <h2>فایل‌های موجود:</h2>
        <ul>
            {% for filename in files %}
            <li><a href="{{ url_for('download_file', filename=filename) }}">{{ filename }}</a></li>
            {% endfor %}
        </ul>
    </div>
    <script>
        let selectedFiles = [];

        document.getElementById('fileInput').addEventListener('change', function() {
            selectedFiles = Array.from(this.files);
            if (selectedFiles.length > 0) {
                let names = selectedFiles.map(f => f.name).join(', ');
                let sizes = selectedFiles.map(f => (f.size / 1024 / 1024).toFixed(2) + ' MB').join(', ');
                document.getElementById('fileName').textContent = 'نام فایل‌ها: ' + names;
                document.getElementById('fileSize').textContent = 'حجم فایل‌ها: ' + sizes;
                document.getElementById('fileInfo').style.display = 'block';
            } else {
                document.getElementById('fileInfo').style.display = 'none';
            }
        });

        document.getElementById('uploadForm').addEventListener('submit', function(event) {
            event.preventDefault();
            if (selectedFiles.length === 0) {
                document.getElementById('status').textContent = 'لطفاً فایل انتخاب کنید.';
                return;
            }

            const progressArea = document.getElementById('progressArea');
            progressArea.innerHTML = ''; 

            // ساخت progress bar برای هر فایل
            selectedFiles.forEach(file => {
                const wrapper = document.createElement('div');
                wrapper.className = 'progressWrapper';
                wrapper.innerHTML = '<p>' + file.name + '</p>' +
                    '<div class="progressContainer">' +
                    '<div class="progressBar" id="bar_' + file.name.replace(/[^a-zA-Z0-9]/g, "_") + '"></div>' +
                    '</div>' +
                    '<div id="percent_' + file.name.replace(/[^a-zA-Z0-9]/g, "_") + '">0%</div>';
                progressArea.appendChild(wrapper);
            });

            const formData = new FormData();
            selectedFiles.forEach(file => formData.append('file', file));

            const xhr = new XMLHttpRequest();
            xhr.open('POST', '/', true);

            xhr.upload.addEventListener('progress', function(event) {
                if (event.lengthComputable) {
                    let loaded = event.loaded;
                    let total = event.total;

                    // نسبت کل به کل فایل‌ها
                    let overallPercent = Math.round((loaded / total) * 100);

                    // تقسیم نسبتاً به هر فایل
                    let accumulated = 0;
                    selectedFiles.forEach(file => {
                        let fakeProgress = Math.min(100, Math.max(0, Math.round(overallPercent))); 
                        let safeName = file.name.replace(/[^a-zA-Z0-9]/g, "_");
                        document.getElementById('bar_' + safeName).style.width = fakeProgress + '%';
                        document.getElementById('percent_' + safeName).textContent = fakeProgress + '%';
                    });
                }
            });

            xhr.onload = function() {
                if (xhr.status === 200) {
                    document.getElementById('status').textContent = 'فایل‌ها با موفقیت آپلود شدند!';
                    fetch('/')
                        .then(response => response.text())
                        .then(data => {
                            const parser = new DOMParser();
                            const doc = parser.parseFromString(data, 'text/html');
                            document.querySelector('ul').innerHTML = doc.querySelector('ul').innerHTML;
                        });
                } else {
                    document.getElementById('status').textContent = 'خطا در آپلود فایل‌ها.';
                }
            };

            xhr.onerror = function() {
                document.getElementById('status').textContent = 'خطا در آپلود فایل‌ها.';
            };

            xhr.send(formData);
        });
    </script>
</body>
</html>
'''

@app.route('/', methods=['GET', 'POST'])
def upload_file():
    if request.method == 'POST':
        files = request.files.getlist('file')
        success = False
        for file in files:
            if file and allowed_file(file.filename):
                filename = file.filename
                file_path = os.path.join(app.config['UPLOAD_FOLDER'], filename)
                file.save(file_path)
                success = True
        return jsonify(success=success)

    files = os.listdir(app.config['UPLOAD_FOLDER'])
    return render_template_string(UPLOAD_HTML, files=files, status='')

@app.route('/uploads/<filename>')
def download_file(filename):
    return send_from_directory(app.config['UPLOAD_FOLDER'], filename)

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000)
