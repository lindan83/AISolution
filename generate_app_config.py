import argparse
import os.path
import random
import re
import shutil
import string
import zipfile


def parse_arguments():
    parser = argparse.ArgumentParser("生成app打包配置")
    parser.add_argument("-app_id", type=str, help="APP_ID", required=True)
    parser.add_argument("-save_path", type=str, help="保存路径", required=False)
    parser.add_argument("-pkg_name", type=str, help="包名", required=True)
    parser.add_argument("-pkg_file_name", type=str, help="保存包名的文件名称，默认为local.properties", required=False)
    parser.add_argument("-gen_maven_credential",type=str, help="是否生成私库凭据文件", required=False, default='n')
    arguments = parser.parse_args()
    return arguments


def generate_random_string(min_len, max_len):
    """生成指定最短长度和最长长度的随机字符串"""
    data = string.ascii_letters + string.digits
    random_length = random.randint(min_len, max_len)
    random_string = ''.join(random.sample(data, random_length))
    return random_string


def is_valid_java_package_name(package_name):
    """检测包名是否合法"""
    java_keywords = {
        'abstract', 'assert', 'boolean', 'break', 'byte', 'case', 'catch', 'char', 'class',
        'const', 'continue', 'default', 'do', 'double', 'else', 'enum', 'extends', 'final',
        'finally', 'float', 'for', 'goto', 'if', 'implements', 'import', 'instanceof', 'int',
        'interface', 'long', 'native', 'new', 'package', 'private', 'protected', 'public',
        'return', 'short', 'static', 'strictfp', 'super', 'switch', 'synchronized', 'this',
        'throw', 'throws', 'transient', 'try', 'void', 'volatile', 'while'
    }

    # 检查基本格式
    if not re.fullmatch(r'^[a-zA-Z_][a-zA-Z0-9_]*(\.[a-zA-Z_][a-zA-Z0-9_]*)*$', package_name):
        return False

    # 检查每一部分是否java关键字
    parts = package_name.split('.')
    for part in parts:
        if part in java_keywords:
            return False

    return True



def create_local_prop_file(pkg_file_name, package_name, save_path):
    """根据包名和指定文件名在指定位置处创建local.properties"""
    if not os.path.exists(save_path):
        os.makedirs(save_path)

    local_prop_file = os.path.join(save_path, pkg_file_name)

    if os.path.exists(local_prop_file) and os.path.isfile(local_prop_file):
        os.remove(local_prop_file)

    with open(local_prop_file, 'w') as f:
        f.write('PKGNAME=' + package_name)


def create_maven_prop_file(save_path):
    """创建私库凭据文件maven.properties"""
    if not os.path.exists(save_path):
        os.makedirs(save_path)

    maven_prop_file = os.path.join(save_path, 'maven.properties')

    if os.path.exists(maven_prop_file) and os.path.isfile(maven_prop_file):
        os.remove(maven_prop_file)

    with open(maven_prop_file, 'w') as f:
        f.write('mavenUsername=app')
        f.write(os.linesep)
        f.write('mavenPassword=TisBtlciRU2UJ37e')
        f.write(os.linesep)
        f.write('mavenReleaseRepo=https://nexus.xcreditech.com/repository/android-mib-group/')


def create_jks(app_id, save_path):
    """生成jks密钥文件"""
    # 别名以appid为值
    key_alias = app_id
    # 生成随机密钥库密码
    store_pass = generate_random_string(6, 15)
    # 生成随机姓名
    name = generate_random_string(1, 30)
    # 生成随机组织单位名称
    organization = generate_random_string(1, 30)
    # 生成随机组织名称
    name_in_organization = generate_random_string(1, 30)
    # 生成随机城市名称
    city = generate_random_string(1, 30)
    # 生成随机省份名称
    province = generate_random_string(1, 30)
    # 生成随机双字母国家码
    country_code = generate_random_string(2, 2)

    # 输出key.properties
    if not os.path.exists(save_path):
        os.makedirs(save_path)

    keystore_dir = os.path.join(save_path, "keystore")
    if os.path.exists(keystore_dir):
        shutil.rmtree(keystore_dir)

    os.mkdir(keystore_dir)

    key_prop_file = os.path.join(keystore_dir, 'key.properties')
    key_store_file = os.path.join(keystore_dir, app_id + ".jks")

    with open(key_prop_file, 'w') as f:
        f.write('debug.key_file=/keystore/' + os.path.basename(key_store_file) + '\n')
        f.write('debug.key_alias=' + key_alias + '\n')
        f.write('debug.store_password=' + store_pass + '\n')
        f.write('debug.key_password=' + store_pass + '\n')
        f.write('release.key_file=/keystore/' + os.path.basename(key_store_file) + '\n')
        f.write('release.key_alias=' + key_alias + '\n')
        f.write('release.store_password=' + store_pass + '\n')
        f.write('release.key_password=' + store_pass + '\n')

    # 生成命令行应答参数文件
    temp_file = os.path.join(".", 'temp')
    with open(temp_file, 'w') as f:
        f.write(name)
        f.write('\n')
        f.write(organization)
        f.write('\n')
        f.write(name_in_organization)
        f.write('\n')
        f.write(city)
        f.write('\n')
        f.write(province)
        f.write('\n')
        f.write(country_code)
        f.write('\n')
        f.write('y')
        f.write('\n')

    keytool = "keytool"
    if os.environ.get("KEY_TOOL"):
        keytool = os.environ.get("KEY_TOOL")
    cmd = (keytool + ' -genkey -alias ' + key_alias
           + ' -storepass ' + store_pass
           + ' -keyalg RSA -keysize 2048 -validity 36500 -keystore '
           + str(key_store_file)
           + ' < ./temp')

    result = os.system(cmd)

    # 移除临时文件
    os.remove(temp_file)

    return result


def compress_keystore(keystore, app_id):
    """压缩keystore目录"""
    with zipfile.ZipFile(os.path.join(os.path.dirname(keystore), f'keystore_{app_id}.zip'), 'w',
                         zipfile.ZIP_DEFLATED) as zip_file:
        for path, _, filenames in os.walk(keystore):
            for filename in filenames:
                zip_file.write(str(os.path.join(path, filename)),
                               str(os.path.join(os.path.basename(keystore), filename)))
    # 删除目录
    shutil.rmtree(keystore)


def compress_outer_dir(save_path):
    """压缩最外层目录"""
    print(save_path)
    print(os.path.dirname(save_path))
    dirname = os.path.basename(save_path)
    print(dirname)
    with zipfile.ZipFile(os.path.join(os.path.dirname(save_path), f'{dirname}.zip'), 'w',
                         zipfile.ZIP_DEFLATED) as zip_file:
        for path, _, filenames in os.walk(save_path):
            for filename in filenames:
                zip_file.write(str(os.path.join(path, filename)),
                               str(os.path.join(os.path.basename(save_path), filename)))


if __name__ == '__main__':
    args = parse_arguments()
    appid = args.app_id
    pkg_name = args.pkg_name
    gen_maven_credential = args.gen_maven_credential
    gen_maven_credential = gen_maven_credential and gen_maven_credential.lower() in ['y', 'yes', 'ok', 'true', '1']

    if not is_valid_java_package_name(pkg_name):
        print(f'包名不合法：{pkg_name}')
        exit(-1)
    local_prop_file_name = args.pkg_file_name if args.pkg_file_name else 'local.properties'
    save_dir = args.save_path if args.save_path else '.'

    if not os.path.isabs(save_dir):
        save_dir = os.path.abspath(save_dir)
    save_dir = os.path.join(save_dir, appid)

    create_local_prop_file(local_prop_file_name, pkg_name, save_dir)

    ret = create_jks(appid, save_dir)
    if ret == 0:
        print('创建签名文件成功', save_dir)
        compress_keystore(os.path.join(str(save_dir), 'keystore'), appid)
    else:
        print(
            '创建签名文件失败:%s' % appid)
        exit(-1)

    create_local_prop_file(local_prop_file_name, pkg_name, save_dir)
    print('创建local.properties成功')

    if gen_maven_credential:
        create_maven_prop_file(save_dir)
        print('创建maven.properties成功')

    compress_outer_dir(save_dir)
    print('打包完成')

# python3 generate_app_config.py -app_id <appid> -pkg_name <pkgname> -pkg_file_name local.properties -gen_maven_credential yes
