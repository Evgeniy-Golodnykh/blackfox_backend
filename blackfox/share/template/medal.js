// Собрано из приложения: scripts/build-share-medal.js. Не править руками.
window.BFNMedal = (function () {
const modules = {
'./figures': function (exports, require) {
"use strict";
// The figures on the medals: athletes and things drawn with one kind of
// line. A 100×100 box; every part is a stroke, a filled shape or a cut-out.
Object.defineProperty(exports, "__esModule", { value: true });
exports.FIGURES = void 0;
const circle = (x, y, r) => `M${x - r} ${y}a${r} ${r} 0 1 0 ${2 * r} 0a${r} ${r} 0 1 0 ${-2 * r} 0Z`;
/** A limb: a thick line through the joints. */
const limb = (width, ...points) => ({
    kind: 'line',
    width,
    d: `M${points.map((p) => p.join(' ')).join('L')}`,
});
const curve = (width, d) => ({ kind: 'line', width, d });
const ring = (x, y, r, width) => curve(width, circle(x, y, r));
const dot = (x, y, r) => ({ kind: 'fill', d: circle(x, y, r) });
const hole = (x, y, r) => ({ kind: 'cut', d: circle(x, y, r) });
const fill = (d) => ({ kind: 'fill', d });
const cut = (d) => ({ kind: 'cut', d });
const HEAD = 8.5;
const TORSO = 14;
const LEG = 11;
const ARM = 8;
exports.FIGURES = {
    run: [
        dot(62, 13, HEAD),
        limb(TORSO, [55, 30], [47, 52]),
        limb(ARM, [56, 28], [70, 41], [82, 31]),
        limb(ARM, [53, 28], [36, 33], [30, 48]),
        limb(LEG, [48, 54], [67, 61], [61, 82], [69, 84]),
        limb(LEG, [46, 54], [40, 74], [18, 75]),
    ],
    sprint: [
        dot(74, 15, HEAD),
        limb(TORSO, [64, 29], [46, 47]),
        limb(ARM, [65, 28], [77, 42], [91, 35]),
        limb(ARM, [62, 27], [43, 23], [32, 37]),
        limb(LEG, [46, 49], [70, 55], [62, 77]),
        limb(LEG, [44, 49], [33, 69], [9, 70]),
        limb(4, [4, 40], [22, 40]),
        limb(4, [10, 52], [26, 52]),
    ],
    walk: [
        dot(53, 11, HEAD),
        limb(TORSO, [52, 28], [50, 52]),
        limb(ARM, [53, 26], [64, 40], [74, 45]),
        limb(ARM, [50, 26], [39, 39], [37, 53]),
        limb(LEG, [51, 54], [61, 72], [66, 92]),
        limb(LEG, [49, 54], [43, 74], [29, 91]),
    ],
    barbell: [
        limb(5, [6, 13], [94, 13]),
        limb(9, [18, 3], [18, 23]),
        limb(9, [82, 3], [82, 23]),
        dot(50, 29, HEAD),
        limb(ARM, [46, 46], [32, 36], [32, 14]),
        limb(ARM, [54, 46], [68, 36], [68, 14]),
        limb(TORSO, [50, 48], [50, 60]),
        limb(LEG, [47, 62], [32, 73], [34, 93]),
        limb(LEG, [53, 62], [68, 73], [66, 93]),
    ],
    swing: [
        dot(45, 16, HEAD),
        limb(TORSO, [40, 32], [27, 52]),
        limb(ARM, [42, 31], [72, 36]),
        curve(5, 'M74 42C68 28 88 26 88 40'),
        dot(82, 49, 11),
        limb(LEG, [28, 54], [46, 70], [35, 93], [43, 93]),
    ],
    pullUp: [
        limb(6, [10, 7], [90, 7]),
        dot(50, 21, HEAD),
        limb(ARM, [45, 38], [30, 27], [28, 8]),
        limb(ARM, [55, 38], [70, 27], [72, 8]),
        limb(TORSO, [50, 40], [50, 58]),
        limb(LEG, [48, 60], [38, 76], [52, 92]),
        limb(LEG, [52, 60], [61, 75], [52, 84]),
    ],
    sled: [
        dot(57, 29, HEAD),
        limb(TORSO, [46, 40], [28, 52]),
        limb(ARM, [48, 41], [70, 46]),
        limb(LEG, [28, 54], [46, 68], [34, 91]),
        limb(LEG, [26, 54], [20, 74], [3, 90]),
        limb(6, [72, 34], [72, 88]),
        limb(6, [62, 91], [98, 91]),
        fill('M78 62h17a3 3 0 0 1 3 3v19H78Z'),
    ],
    rope: [
        dot(50, 17, HEAD),
        limb(TORSO, [50, 34], [50, 52]),
        limb(ARM, [46, 32], [33, 45], [20, 41]),
        limb(ARM, [54, 32], [67, 45], [80, 41]),
        limb(10, [46, 54], [42, 83]),
        limb(10, [54, 54], [58, 83]),
        curve(3.6, 'M19 40C-8 112 108 112 81 40'),
    ],
    bike: [
        ring(20, 74, 17, 5),
        ring(80, 74, 17, 5),
        limb(4.5, [20, 74], [45, 75], [68, 52], [80, 74]),
        limb(4.5, [45, 75], [37, 52], [68, 52]),
        dot(71, 13, HEAD),
        limb(13, [59, 26], [41, 40]),
        limb(ARM, [61, 26], [65, 41], [77, 45]),
        limb(10, [41, 43], [60, 52], [47, 73]),
    ],
    swim: [
        dot(76, 42, HEAD),
        limb(9, [60, 48], [46, 26], [66, 17]),
        limb(13, [57, 51], [26, 61]),
        curve(6, 'M4 76Q15 66 27 76T50 76T73 76T96 76'),
        curve(6, 'M4 91Q15 81 27 91T50 91T73 91T96 91'),
    ],
    yoga: [
        dot(50, 23, HEAD),
        limb(7.5, [46, 40], [31, 24], [49, 4]),
        limb(7.5, [54, 40], [69, 24], [51, 4]),
        limb(13, [50, 42], [50, 57]),
        limb(LEG, [51, 58], [51, 94]),
        limb(10, [49, 59], [26, 66], [46, 77]),
    ],
    kick: [
        dot(43, 12, HEAD),
        limb(TORSO, [43, 29], [45, 50]),
        limb(ARM, [41, 27], [25, 36], [13, 28]),
        limb(ARM, [46, 27], [60, 37], [72, 30]),
        limb(LEG, [44, 53], [41, 73], [35, 93]),
        limb(LEG, [46, 52], [64, 60], [78, 76]),
        dot(91, 62, 8),
    ],
    start: [
        dot(82, 36, HEAD),
        limb(TORSO, [66, 42], [42, 36]),
        limb(ARM, [68, 44], [72, 66], [72, 84]),
        limb(LEG, [40, 39], [58, 58], [43, 80]),
        limb(LEG, [38, 38], [26, 62], [7, 80]),
        limb(5, [2, 92], [98, 92]),
    ],
    win: [
        dot(50, 24, HEAD),
        limb(ARM, [45, 41], [31, 29], [25, 8]),
        limb(ARM, [55, 41], [69, 29], [75, 8]),
        limb(TORSO, [50, 43], [50, 58]),
        limb(LEG, [47, 61], [41, 77], [33, 94]),
        limb(LEG, [53, 61], [59, 77], [67, 94]),
    ],
    dumbbell: [
        limb(8, [33, 67], [67, 33]),
        limb(12, [19, 55], [45, 81]),
        limb(12, [55, 19], [81, 45]),
        limb(9, [13, 67], [33, 87]),
        limb(9, [67, 13], [87, 33]),
    ],
    kettlebell: [
        curve(8, 'M34 40C24 10 76 10 66 40'),
        fill('M50 32C28 32 18 48 18 64c0 10 5 18 11 24h42c6-6 11-14 11-24C82 48 72 32 50 32Z'),
    ],
    stairs: [limb(9, [6, 88], [30, 88], [30, 66], [52, 66], [52, 44], [74, 44], [74, 22], [94, 22])],
    timer: [
        ring(50, 57, 33, 8),
        limb(8, [41, 10], [59, 10]),
        limb(8, [50, 57], [63, 43]),
        limb(7, [80, 22], [86, 28]),
    ],
    peak: [
        fill('M3 86L36 26q4-6 8 0L58 50l8-12q4-5 8 0L97 86Z'),
        cut('M40 31L30 50l7-4 6 6 5-7 3 2Z'),
    ],
    egg: [
        fill('M50 5C71 5 85 38 85 59a35 35 0 0 1-70 0C15 38 29 5 50 5Z'),
        cut('M27 62c0-17 6-30 14-38l6 4c-7 8-12 19-12 34Z'),
    ],
    drumstick: [
        limb(9, [44, 58], [20, 82]),
        dot(13, 80, 8),
        dot(22, 89, 8),
        fill('M39 63C25 47 33 17 58 8c25-8 42 13 33 36-8 22-35 34-52 19Z'),
        cut('M66 17c12 1 18 10 17 21h-6c0-8-4-14-12-15Z'),
    ],
    aim: [
        ring(46, 54, 36, 7),
        ring(46, 54, 17, 7),
        limb(6, [46, 54], [82, 18]),
        limb(6, [74, 10], [76, 24], [90, 26]),
    ],
    balance: [
        limb(7, [50, 10], [50, 86]),
        limb(7, [30, 90], [70, 90]),
        limb(6, [14, 24], [86, 24]),
        limb(4, [20, 26], [8, 54]),
        limb(4, [20, 26], [32, 54]),
        limb(4, [80, 26], [68, 54]),
        limb(4, [80, 26], [92, 54]),
        fill('M3 56h34a17 15 0 0 1-34 0Z'),
        fill('M63 56h34a17 15 0 0 1-34 0Z'),
    ],
    apple: [
        fill('M50 34C40 26 14 26 14 54c0 22 16 40 26 40 5 0 6-2 10-2s5 2 10 2c10 0 26-18 26-40C86 26 60 26 50 34Z'),
        curve(6, 'M50 32C50 22 52 16 56 10'),
        fill('M60 22C62 8 76 4 86 8 84 20 72 26 60 22Z'),
    ],
    flame: [
        fill('M54 3C58 24 84 34 84 62 84 84 68 97 50 97S16 84 16 62C16 48 24 40 30 30c3 8 6 12 11 14C39 28 42 12 54 3Z'),
        cut('M51 54c3 10 14 14 14 26 0 9-7 14-15 14s-15-5-15-14c0-7 4-11 7-15 2 3 3 4 5 5 0-7 1-12 4-16Z'),
    ],
    notebook: [
        fill('M26 6h52a8 8 0 0 1 8 8v72a8 8 0 0 1-8 8H26Z'),
        limb(7, [16, 24], [30, 24]),
        limb(7, [16, 50], [30, 50]),
        limb(7, [16, 76], [30, 76]),
        cut('M44 30h28v7H44Z'),
        cut('M44 47h28v7H44Z'),
        cut('M44 64h16v7H44Z'),
    ],
    book: [
        fill('M46 24C36 14 18 14 4 18v62c14-4 32-3 42 6Z'),
        fill('M54 24C64 14 82 14 96 18v62c-14-4-32-3-42 6Z'),
        cut('M62 36q12-6 25-4v6q-13-2-25 4Z'),
        cut('M62 54q12-6 25-4v6q-13-2-25 4Z'),
    ],
    scale: [
        fill('M22 8h56a14 14 0 0 1 14 14v56a14 14 0 0 1-14 14H22A14 14 0 0 1 8 78V22A14 14 0 0 1 22 8Z'),
        cut('M24 42a26 24 0 0 1 52 0l-14 8H38Z'),
        limb(5, [50, 46], [60, 26]),
    ],
    down: [limb(10, [8, 22], [36, 50], [54, 36], [88, 74]), limb(10, [88, 46], [88, 74], [60, 74])],
    up: [limb(10, [8, 74], [36, 46], [54, 60], [88, 22]), limb(10, [88, 50], [88, 22], [60, 22])],
    tape: [
        fill('M42 12a34 34 0 1 0 0 68h52V62H76A34 34 0 0 0 42 12Z'),
        hole(42, 46, 17),
        dot(42, 46, 8),
        cut('M60 70h4v10h-4Z'),
        cut('M71 70h4v10h-4Z'),
        cut('M82 70h4v10h-4Z'),
    ],
    shirt: [fill('M34 10L8 24 2 46l16 4 4-8v50h56V42l4 8 16-4-6-22L66 10c-4 10-28 10-32 0Z')],
    flag: [
        limb(7, [18, 6], [18, 96]),
        fill('M22 10C40 2 56 20 90 10v44C56 64 40 46 22 54Z'),
        cut('M39 8.5q8.5 1.5 17 4.8v14.5q-8.5-3.5-17-5Z'),
        cut('M22 24q8-3 17-1.5v15q-9-1.5-17 1.5Z'),
        cut('M56 28q8.5 3 17 3.5v14.5q-8.5-.5-17-3.5Z'),
    ],
};
},
'./foxMark': function (exports, require) {
"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
exports.FOX_MARK = void 0;
// The BFN mark (components/brand/LogoMark) as bare paths, 45×40 — for the
// goal's medal.
exports.FOX_MARK = [
    'M8.13475 12.7673C8.20538 13.2979 8.28758 13.8272 8.35908 14.3582C8.43357 14.909 8.46482 15.4684 8.57998 16.011C8.79618 17.0313 9.04492 18.0458 9.30778 19.0562C9.54667 19.975 9.9324 20.846 10.3704 21.6901C10.7784 22.4765 11.2647 23.2204 11.8722 23.8846C12.3859 24.447 12.9498 24.9631 13.6519 25.2874C14.041 25.4664 14.4922 25.5263 14.9212 25.6174C15.9581 25.8349 16.998 26.0395 18.0375 26.2475C18.7627 26.3921 19.4885 26.5349 20.2149 26.6757C20.4007 26.7116 20.5895 26.7335 20.777 26.7619C20.7817 26.7417 20.7868 26.7207 20.7915 26.7009C20.7205 26.6596 20.6485 26.6184 20.5775 26.5746C19.7671 26.0828 18.9288 25.6282 18.1535 25.0893C17.0729 24.3389 16.0823 23.4803 15.1443 22.5648C14.7256 22.1572 14.3133 21.7528 14.1536 21.1736C13.9824 20.5464 13.782 19.9259 13.621 19.2959C13.4665 18.6907 13.3265 18.0801 13.2156 17.4661C13.0842 16.7363 12.9801 16.0011 12.8825 15.2659C12.6685 13.6568 12.4613 12.0502 12.5169 10.4226C12.5435 9.65892 12.6026 8.90184 12.8427 8.16745C13.1154 7.33404 13.6095 6.65618 14.3535 6.15118C15.0976 5.64619 15.9525 5.35367 16.8293 5.13789C17.8589 4.88416 18.9118 4.72869 19.973 4.67374C21.3883 4.6003 22.808 4.56234 24.2259 4.5706C26.0389 4.58132 27.8409 4.73563 29.5979 5.21257C30.4742 5.45021 31.3 5.78151 32.0017 6.35665C32.6008 6.84169 33.0179 7.503 33.1889 8.23883C33.3109 8.74506 33.4162 9.26532 33.4333 9.78187C33.462 10.6586 33.438 11.5382 33.3957 12.4149C33.3284 13.8687 33.1654 15.3169 32.9076 16.7507C32.7424 17.6613 32.5685 18.5702 32.3939 19.4787C32.3499 19.7077 32.2928 19.9341 32.2226 20.157C32.0799 20.6075 31.9287 21.0554 31.7688 21.5007C31.7145 21.653 31.6554 21.8184 31.5479 21.9352C31.2431 22.2677 30.9314 22.5994 30.5872 22.8932C29.8462 23.5253 29.1051 24.161 28.3216 24.7424C27.6602 25.2292 26.9457 25.6542 26.244 26.0882C25.9289 26.2825 25.5826 26.4294 25.2503 26.5977L25.2645 26.6613C25.3361 26.6593 25.4076 26.6532 25.4785 26.6431C25.7714 26.5849 26.0621 26.5193 26.3549 26.4612C27.1306 26.311 27.9077 26.1678 28.6825 26.0156C29.6942 25.8163 30.7067 25.6203 31.7145 25.4029C31.9991 25.3462 32.2724 25.2455 32.5236 25.1046C33.3935 24.5922 34.0875 23.8974 34.6702 23.0937C35.2552 22.2954 35.7344 21.4297 36.0966 20.5167C36.3535 19.8653 36.6249 19.2142 36.8013 18.5413C37.0607 17.5511 37.2911 16.5498 37.4435 15.5406C37.6974 13.8693 37.9011 12.1905 38.0857 10.5109C38.2235 9.25294 38.149 7.99664 37.8129 6.7684C37.3905 5.22288 36.531 3.94568 35.2344 2.93678C34.0267 1.99528 32.6426 1.39498 31.1673 0.975801C30.6771 0.836763 30.1779 0.722891 29.6771 0.624284C28.9672 0.485245 28.2561 0.338368 27.5365 0.252964C26.646 0.149406 25.7491 0.0821557 24.8531 0.0466746C23.8782 0.00582976 22.9 -0.0164486 21.9252 0.0144948C20.6087 0.0557526 19.2906 0.111863 17.9904 0.344557C17.1038 0.502986 16.2098 0.635837 15.3361 0.842126C14.4528 1.05572 13.5948 1.35643 12.7755 1.73948C11.745 2.21436 10.8028 2.81219 10.0129 3.60764C9.25528 4.36315 8.68453 5.27381 8.34324 6.27165C8.08637 7.01966 7.89671 7.77468 7.88815 8.5627C7.87959 9.35073 7.86675 10.128 7.90913 10.9082C7.94295 11.53 8.05383 12.148 8.13475 12.7673Z',
    'M44.9997 37.3965C44.9363 32.3199 44.875 27.2431 44.8156 22.1662H44.8207C44.7991 20.7164 44.7774 19.2669 44.7557 17.8176C44.7086 14.2043 44.6625 10.5908 44.6174 6.97716C44.6208 6.86054 44.6166 6.74383 44.605 6.6277C44.56 6.32405 44.2265 6.10827 44.0146 6.26051C43.8271 6.39501 43.6349 6.55839 43.5257 6.75148C43.285 7.1813 43.072 7.62497 42.8878 8.07998C42.6703 8.59566 42.4833 9.12282 42.3278 9.65892C42.1395 10.3384 41.9853 11.0291 41.8569 11.7218C41.7315 12.3964 41.6356 13.0775 41.5607 13.7591C41.4669 14.6119 41.3868 15.4672 41.3389 16.3233C41.2755 17.455 41.24 18.5883 41.213 19.7213C41.2053 20.0423 41.2678 20.3694 41.4999 20.6265C41.7176 20.8744 41.949 21.1108 42.193 21.3349C42.4991 21.6092 42.7495 21.929 42.878 22.2995C42.9829 22.6268 43.0301 22.9688 43.0175 23.3111C42.9529 26.0783 42.8643 28.8455 42.794 31.6126C42.7452 33.5356 42.7136 35.4591 42.6776 37.3825C42.676 37.5127 42.6904 37.6426 42.7204 37.7695C42.7799 38.0282 42.9773 38.211 43.2538 38.2234C43.6391 38.2411 44.0244 38.2382 44.4072 38.2234C44.5159 38.2188 44.6311 38.1524 44.7266 38.0905C44.9826 37.9242 45.0031 37.6684 44.9997 37.3965Z',
    'M28.2236 15.4717C29.3869 14.5162 30.5525 13.5631 31.7204 12.6126C31.9015 12.4648 31.9071 12.3914 31.7059 12.2722C31.078 11.9009 30.4465 11.5345 29.8115 11.1731C29.0516 10.7411 28.2253 10.4498 27.3918 10.1915C26.7571 9.99305 26.1074 9.84228 25.4486 9.74059C24.627 9.61682 23.7935 9.56979 22.9655 9.48975C22.1324 9.57226 21.3036 9.60898 20.4919 9.74348C19.7683 9.86313 19.0547 10.0632 18.3513 10.2774C17.7335 10.4663 17.1132 10.6771 16.5395 10.9627C15.7475 11.3575 14.9983 11.8291 14.2324 12.2738C14.0235 12.3955 14.0299 12.4566 14.2118 12.6064C14.625 12.9459 15.033 13.2917 15.4482 13.6287C16.2501 14.2798 17.0601 14.9222 17.8555 15.5802C18.0182 15.7147 18.1522 15.7151 18.335 15.645C19.4023 15.2324 20.5218 15.0261 21.6593 14.9321C22.8324 14.8351 24.0067 14.8496 25.178 15.0204C25.9777 15.1367 26.7736 15.2704 27.5087 15.5934C27.825 15.7308 28.0057 15.6495 28.2236 15.4717Z',
    'M4.26714 13.4963C4.19778 12.6134 4.14298 11.7292 4.08176 10.8455C4.07235 10.7052 3.99314 10.6392 3.85015 10.6326C3.65536 10.6252 3.6087 10.6784 3.61127 10.928C3.6281 12.4738 3.64594 14.0197 3.66478 15.5658C3.66478 15.7147 3.63781 15.8282 3.45072 15.8298C3.27948 15.8298 3.19771 15.7609 3.19385 15.5823C3.17245 14.6069 3.14505 13.6316 3.11166 12.6563C3.09025 12.0457 3.05129 11.435 3.02603 10.824C3.02004 10.6693 2.94726 10.6235 2.79742 10.6318C2.6159 10.6421 2.62617 10.7691 2.62189 10.8834C2.59578 11.8381 2.56881 12.7928 2.54997 13.748C2.53798 14.3668 2.54055 14.9857 2.5337 15.6046C2.5337 15.8022 2.43609 15.8727 2.23402 15.8476C2.05036 15.8249 2.06277 15.6966 2.06021 15.5703C2.03166 14.0314 2.00312 12.4925 1.97458 10.9536C1.97458 10.9057 1.97458 10.8574 1.96945 10.8096C1.9596 10.6858 1.89667 10.6338 1.76138 10.6318C1.57215 10.6293 1.55674 10.7469 1.55161 10.876C1.53191 11.3711 1.51379 11.8655 1.49723 12.3592C1.46127 13.4373 1.42146 14.5154 1.39791 15.5938C1.39363 15.7774 1.2622 15.8587 1.08582 15.8278C0.928699 15.8001 0.921421 15.6846 0.923133 15.5592C0.942826 14.1163 0.96095 12.6733 0.977504 11.2304C0.977504 11.1066 0.986922 10.9829 0.983497 10.8591C0.978788 10.6908 0.891452 10.6157 0.709504 10.633C0.546392 10.6483 0.542111 10.7613 0.533977 10.8698C0.493734 11.4177 0.46291 11.966 0.417958 12.5135C0.332335 13.545 0.239006 14.5789 0.153811 15.6116C0.102437 16.294 0.0493508 16.9789 0.00739558 17.6646C-0.00817988 17.8828 0.000863443 18.1021 0.0343668 18.3185C0.112712 18.7905 0.484743 19.0814 0.818673 19.378C1.43345 19.9247 1.72242 20.5835 1.68389 21.3873C1.6505 22.0804 1.62595 22.7739 1.61026 23.4679C1.5312 26.8673 1.45385 30.2668 1.37822 33.6664C1.34954 34.9041 1.32171 36.1419 1.26605 37.3751C1.24679 37.8108 1.62353 38.1887 2.0662 38.161C2.22931 38.1507 2.39414 38.161 2.5581 38.159C3.01619 38.154 3.32614 37.8582 3.31672 37.4139C3.2936 36.3494 3.2585 35.2854 3.23452 34.2205C3.19685 32.5652 3.16189 30.9097 3.12964 29.2539H3.09838C3.09838 28.7588 3.10909 28.2637 3.09838 27.7686C3.04444 25.591 2.9768 23.4142 2.93313 21.2367C2.92714 20.9359 2.99863 20.6244 3.08768 20.3331C3.23966 19.838 3.63952 19.5034 4.01327 19.1618C4.34762 18.8565 4.61776 18.5182 4.60963 18.0536C4.6015 17.5804 4.56939 17.1068 4.53214 16.6344C4.44737 15.5897 4.34891 14.5434 4.26714 13.4963Z',
    'M19.8591 39.5003C19.4686 38.6881 19.0784 37.8754 18.6882 37.0624C18.439 36.5442 18.1869 36.0276 17.9399 35.509C17.7686 35.148 17.5974 34.8419 17.1157 34.7288C16.5027 34.5852 15.917 34.3286 15.3301 34.0934C14.8078 33.8839 14.2915 33.6553 13.7889 33.4024C12.6961 32.8478 11.6578 32.1988 10.6867 31.4633C9.76259 30.7622 8.89317 29.9966 8.08551 29.1726C8.03798 29.1248 8.0123 29.0567 7.97591 28.9981L7.86246 29.0654C7.94337 29.2939 8.00545 29.5312 8.10905 29.7502C8.50891 30.596 8.88908 31.4525 9.33688 32.2744C10.1631 33.7961 11.2413 35.1778 12.5289 36.3651C13.2528 37.0331 14.023 37.6507 14.8865 38.1392C15.5565 38.5188 16.2608 38.8459 16.9672 39.1611C17.8949 39.5737 18.8868 39.7998 19.8856 39.9933C20.0359 40.0222 20.0736 39.9554 20.0231 39.8336C19.9772 39.7198 19.913 39.6121 19.8591 39.5003Z',
    'M37.9581 29.0822C37.8725 29.1648 37.7868 29.2473 37.7038 29.3298C36.7743 30.2614 35.7773 31.1212 34.6877 31.8746C34.174 32.2298 33.6525 32.5805 33.1037 32.8825C32.3759 33.2823 31.6297 33.6478 30.8775 33.9965C30.4322 34.2027 29.9613 34.3616 29.4955 34.5246C29.1505 34.645 28.7926 34.7308 28.4458 34.8493C28.3621 34.8866 28.2949 34.9514 28.2561 35.032C28.0155 35.5015 27.7809 35.9741 27.5523 36.4496C27.01 37.5719 26.471 38.6956 25.9353 39.8208C25.9194 39.8699 25.9104 39.9208 25.9084 39.9722C25.9614 39.9788 26.0192 40.0015 26.0672 39.9896C26.795 39.8051 27.5318 39.6422 28.2484 39.4219C29.5756 39.0142 30.7824 38.3702 31.9067 37.5838C32.7826 36.9711 33.5969 36.2871 34.287 35.483C34.8136 34.8695 35.3183 34.2345 35.7854 33.5773C36.1766 33.0174 36.5327 32.4354 36.8518 31.8345C37.1763 31.2338 37.4512 30.6071 37.732 29.9862C37.8643 29.6949 37.9636 29.3904 38.0775 29.0917L38.0154 29.0624C37.9949 29.0686 37.9709 29.0699 37.9581 29.0822Z',
    'M38.0488 18.6659C37.5083 19.9612 36.9697 21.2568 36.4331 22.5528C36.3792 22.682 36.3826 22.795 36.4836 22.9155C36.6159 23.0735 36.7204 23.2534 36.8381 23.4234C37.4289 24.276 38.0206 25.1287 38.6131 25.9814C38.6499 26.0342 38.7141 26.0692 38.7796 26.1249C39.1833 24.0856 38.8507 19.7428 38.1837 18.4543C38.1335 18.5216 38.0884 18.5924 38.0488 18.6659Z',
    'M9.50471 22.54C9.26668 21.9686 9.03378 21.3955 8.79875 20.8233C8.49564 20.0886 8.19125 19.3531 7.88558 18.6168C7.86417 18.5656 7.81537 18.5248 7.74815 18.4394C6.97027 20.9916 6.80202 23.529 7.1672 26.1191C7.26708 26.0516 7.354 25.9678 7.42407 25.8716C8.10006 24.8946 8.76921 23.9135 9.45077 22.9398C9.54752 22.8016 9.5655 22.6873 9.50471 22.54Z',
    'M20.8018 35.2458H20.2337L20.2046 35.2908C20.333 35.389 20.4555 35.4909 20.5852 35.5853C21.3331 36.1291 22.0836 36.6684 22.8276 37.2175C22.9496 37.3079 23.028 37.3025 23.1432 37.2175C23.9489 36.623 24.7597 36.0346 25.5671 35.4434C25.615 35.4014 25.6589 35.3553 25.6981 35.3056C25.6362 35.2837 25.5718 35.2688 25.5063 35.2611C23.9383 35.2539 22.3701 35.2488 20.8018 35.2458Z',
];
},
'./art': function (exports, require) {
"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
exports.SPORTS = exports.SPORT_LEVELS = void 0;
exports.medalArt = medalArt;
exports.SPORT_LEVELS = [
    [5, 'bronze'],
    [25, 'silver'],
    [50, 'mint'],
    [100, 'gold'],
];
exports.SPORTS = {
    run: ['Бег', 'run'],
    strength: ['Силовая', 'barbell'],
    functional: ['Функциональная', 'swing'],
    crossfit: ['CrossFit', 'pullUp'],
    hyrox: ['HYROX', 'sled'],
    cardio: ['Кардио', 'rope'],
    bike: ['Велосипед', 'bike'],
    swim: ['Плавание', 'swim'],
    yoga: ['Йога', 'yoga'],
    game: ['Игровой спорт', 'kick'],
};
const art = (shape, metal, figure, label, title, count, more = {}) => ({ shape, metal, figure, label, title, count, ...more });
const MEDALS = {
    'kg-1': art('weight', 'bronze', 'scale', '−1 кг', 'Первый килограмм', 1),
    'kg-3': art('weight', 'bronze', 'down', '−3 кг', '−3 кг от старта', 3),
    'up-1': art('weight', 'bronze', 'scale', '+1 кг', 'Первый килограмм набран', 1),
    'up-3': art('weight', 'bronze', 'up', '+3 кг', '+3 кг от старта', 3),
    'pct-5': art('weight', 'silver', 'tape', '−5%', '−5% веса', 5),
    'pct-10': art('weight', 'mint', 'shirt', '−10%', '−10% веса', 10),
    half: art('weight', 'silver', 'flag', '½', 'Половина пути', 13),
    goal: art('goal', 'gold', 'fox', '', 'Цель достигнута', 48),
    'streak-7': art('norm', 'bronze', 'flame', '7', '7 дней в норме', 7),
    'streak-14': art('norm', 'silver', 'flame', '14', '14 дней в норме', 14),
    'streak-30': art('norm', 'mint', 'flame', '30', '30 дней в норме', 30),
    'streak-100': art('norm', 'gold', 'flame', '100', '100 дней в норме', 100),
    'log-30': art('diary', 'silver', 'notebook', '30', '30 дней с дневником', 30),
    'log-100': art('diary', 'mint', 'book', '100', '100 дней с дневником', 100),
    'wo-1': art('workouts', 'bronze', 'start', '1', 'Первая тренировка', 1),
    'wo-10': art('workouts', 'bronze', 'dumbbell', '10', '10 тренировок', 10),
    'wo-25': art('workouts', 'silver', 'kettlebell', '25', '25 тренировок', 25),
    'wo-50': art('workouts', 'mint', 'stairs', '50', '50 тренировок', 50),
    'wo-100': art('workouts', 'gold', 'win', '100', '100 тренировок', 100),
    'wk-4': art('rhythm', 'bronze', 'walk', '4 нед', '4 недели в ритме', 4),
    'wk-8': art('rhythm', 'silver', 'run', '8 нед', '8 недель в ритме', 8),
    'wk-12': art('rhythm', 'mint', 'sprint', '12 нед', '12 недель в ритме', 12),
    'h-10': art('rhythm', 'silver', 'timer', '10 ч', '10 часов в движении', 2, { pieces: 5 }),
    'h-50': art('rhythm', 'gold', 'peak', '50 ч', '50 часов в движении', 5, { pieces: 10 }),
    'pr-7': art('macros', 'bronze', 'egg', '7', 'Белок: 7 дней', 7),
    'pr-30': art('macros', 'silver', 'drumstick', '30', 'Белок: 30 дней', 30),
    'bj-1': art('macros', 'bronze', 'aim', '1', 'Точный день', 1, { all: true }),
    'bj-7': art('macros', 'mint', 'balance', '7', '7 точных дней', 7, { all: true }),
    'bj-30': art('macros', 'gold', 'apple', '30', '30 точных дней', 30, { all: true }),
};
/** `wo-10`, or a sport's level: `sp-run-25`. */
function medalArt(id) {
    const known = MEDALS[id];
    if (known)
        return known;
    const [, sport, level] = /^sp-([a-z]+)-(\d+)$/.exec(id) ?? [];
    const found = exports.SPORT_LEVELS.find(([n]) => String(n) === level);
    if (!sport || !found || !(sport in exports.SPORTS))
        return null;
    const [name, figure] = exports.SPORTS[sport];
    return art('sport', found[1], figure, String(found[0]), `${name}: ${found[0]} тренировок`, found[0]);
}
},
'./draw': function (exports, require) {
"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
exports.GLOW_ROOM = void 0;
exports.medalXml = medalXml;
const art_1 = require("./art");
const figures_1 = require("./figures");
const foxMark_1 = require("./foxMark");
// [light, body, shade, the face's dark]
const METALS = {
    bronze: ['#FFE3CB', '#D99A6C', '#7A4426', '#2A1A11'],
    silver: ['#FFFFFF', '#B9C0C6', '#59616A', '#191C1F'],
    mint: ['#D6FFEE', '#5FE3B0', '#0F8A61', '#0C211A'],
    gold: ['#FFF4C9', '#EBC25C', '#93671A', '#2A1F0B'],
    locked: ['#6A6F75', '#4A4F55', '#2E3236', '#151719'],
};
/** Around an earned one: the metal's own light. */
const GLOWS = {
    bronze: '#E8935A',
    silver: '#DCE6EE',
    mint: '#5FE3B0',
    gold: '#F2C14E',
};
/** Room for the glow on every side, in the medal's 200 units. */
exports.GLOW_ROOM = 40;
const HUB = '#0C0D0E';
const TOP = -Math.PI / 2;
const TURN = 2 * Math.PI;
const n2 = (n) => String(Math.round(n * 100) / 100);
const polar = (r, t) => [100 + r * Math.cos(t), 100 + r * Math.sin(t)];
const at = ([x, y]) => `${n2(x)} ${n2(y)}`;
const segment = (a, b) => `M${at(a)}L${at(b)}`;
const far = ([x, y]) => Math.hypot(x - 100, y - 100);
const toward = (edge, t, k) => {
    const [x, y] = edge(t);
    return [100 + (x - 100) * k, 100 + (y - 100) * k];
};
/** The outline from the top clockwise, or its first `part` (0…1). */
function outline(edge, scale = 1, part = 1) {
    const points = [];
    for (let i = 0; i <= 360; i += 1)
        points.push(toward(edge, TOP + (i / 360) * TURN, scale));
    if (part >= 1)
        return `M${points.slice(0, 360).map(at).join('L')}Z`;
    // By length, not by angle: the edge isn't a circle.
    const steps = points
        .slice(1)
        .map((p, i) => Math.hypot(p[0] - points[i][0], p[1] - points[i][1]));
    let left = steps.reduce((a, b) => a + b, 0) * part;
    const shown = [points[0]];
    for (let i = 0; i < steps.length && left > 0; i += 1) {
        shown.push(points[i + 1]);
        left -= steps[i];
    }
    return `M${shown.map(at).join('L')}`;
}
/** A regular polygon with rounded corners. */
const polygon = (sides, turn, r, round) => (t) => {
    const step = TURN / sides;
    const q = ((((t + turn) % step) + step) % step) - step / 2;
    return polar(r / Math.cos(q) - Math.pow(Math.abs(q) / (step / 2), 5) * round, t);
};
function edgeOf({ shape, count }) {
    switch (shape) {
        case 'norm': {
            const petals = Math.min(count, 60);
            const depth = petals <= 7 ? 7 : petals <= 14 ? 4 : petals <= 30 ? 2.4 : 1.3;
            return (t) => polar(84 + depth * Math.cos(petals * (t - TOP)), t);
        }
        case 'diary':
            return (t) => {
                const c = Math.abs(Math.cos(t));
                const s = Math.abs(Math.sin(t));
                return polar(80 / Math.pow(c ** 4.2 + s ** 4.2, 1 / 4.2), t);
            };
        case 'workouts':
            return polygon(6, 0, 80, 5);
        case 'sport':
            return polygon(8, Math.PI / 2, 80, 2.4);
        case 'rhythm':
            return (t) => polar(80 + 7.5 * Math.cos(3 * (t - TOP)) + 1.2 * Math.cos(6 * (t - TOP)), t);
        case 'macros':
            return (t) => polar(60 + 27 * Math.pow(Math.abs(Math.cos(1.5 * (t - TOP))), 0.62), t);
        case 'goal':
            return (t) => polar(86 + 1.6 * Math.cos(48 * t), t);
        case 'weight':
            return (t) => polar(86, t);
    }
}
/** One stroke of many lines: far fewer nodes than a path for each. */
const strokes = (d, ink, width, opacity, cap = 'round') => d.length
    ? `<path d="${d.join('')}" fill="none" stroke="${ink}" stroke-width="${width}" stroke-opacity="${opacity}" stroke-linecap="${cap}"/>`
    : '';
const FAINT = 0.34;
function engraving(art, edge, ink, on) {
    const faint = on ? FAINT : 0.5;
    const { count } = art;
    switch (art.shape) {
        case 'weight': {
            const lines = Array.from({ length: 26 }, (_, i) => {
                const points = [];
                for (let x = 6; x <= 194; x += 4) {
                    const k = (x - 6) / 188;
                    points.push([
                        x,
                        -28 + i * 9.2 + 46 * (k * k * (3 - 2 * k)) + 9 * Math.sin(k * 6.3 + i * 0.22),
                    ]);
                }
                return `M${points.map(at).join('L')}`;
            });
            const lit = (i) => on && i >= 20 - count && i < (count > 10 ? 26 : 20);
            return (strokes(lines.filter((_, i) => !lit(i)), ink, 1, faint) +
                strokes(lines.filter((_, i) => lit(i)), ink, 2.6, 1));
        }
        case 'norm': {
            const width = count <= 7 ? 30 : count <= 14 ? 17 : count <= 30 ? 9 : 3.4;
            const layers = count <= 7 ? 4 : count <= 14 ? 3 : count <= 30 ? 2 : 1;
            const petal = (i, j) => {
                const a = (TURN * i) / count;
                const k = 1 - j * 0.22;
                const turn = (x, y) => at([
                    100 + x * Math.cos(a) - (y - 100) * Math.sin(a),
                    100 + x * Math.sin(a) + (y - 100) * Math.cos(a),
                ]);
                const w = width * k;
                const [base, low, high, tip] = [58 - j * 2, 50 - j, 26 + j * 5, 15 + j * 7];
                return (`M${turn(0, base)}C${turn(-w, low)} ${turn(-w * 0.75, high)} ${turn(0, tip)}` +
                    `C${turn(w * 0.75, high)} ${turn(w, low)} ${turn(0, base)}Z`);
            };
            return Array.from({ length: layers }, (_, j) => {
                const d = Array.from({ length: count }, (__, i) => petal(i, j));
                const tint = on && j === 0 ? `<path d="${d.join('')}" fill="${ink}" fill-opacity="0.16"/>` : '';
                return (tint +
                    (j === 0
                        ? strokes(d, ink, count > 30 ? 0.9 : 1.5, on ? 0.95 : 0.6)
                        : strokes(d, ink, 0.8, faint + 0.1)));
            }).join('');
        }
        case 'diary': {
            const rays = Array.from({ length: count }, (_, i) => {
                const t = TOP + (i / count) * TURN;
                const inner = count <= 30 ? (i % 5 ? 56 : 46) : i % 10 ? (i % 2 ? 54 : 62) : 46;
                return segment(polar(inner, t), toward(edge, t, 0.9));
            });
            return strokes(rays, ink, count <= 30 ? 3.2 : 1.5, on ? 0.85 : 0.55);
        }
        case 'workouts': {
            // A hundred rhombs, lit clockwise from the top.
            const [w, h] = [10.4, 19];
            let cells = [];
            for (let row = -10; row <= 10; row += 1) {
                for (let col = -10; col <= 10; col += 1) {
                    const p = [100 + col * w + (row % 2 ? w / 2 : 0), 100 + (row * h) / 2];
                    const t = Math.atan2(p[1] - 100, p[0] - 100);
                    if (far(p) >= 45 && far(p) <= far(edge(t)) * 0.93 - 3)
                        cells.push(p);
                }
            }
            const angle = ([x, y]) => {
                const a = Math.atan2(x - 100, 100 - y);
                return a < -0.06 ? a + TURN : a;
            };
            cells = cells
                .sort((a, b) => far(b) - far(a))
                .slice(0, 100)
                .sort((a, b) => angle(a) - angle(b));
            const rhomb = ([x, y]) => {
                const [dx, dy] = [w / 2 - 0.7, h / 2 - 1.1];
                return `M${at([x, y - dy])}L${at([x + dx, y])}L${at([x, y + dy])}L${at([x - dx, y])}Z`;
            };
            const lit = on ? cells.slice(0, count) : [];
            const rest = cells.slice(lit.length);
            return (strokes(rest.map(rhomb), ink, 0.8, faint) +
                (lit.length ? `<path d="${lit.map(rhomb).join('')}" fill="${ink}"/>` : ''));
        }
        case 'sport': {
            // A dial of a hundred marks, lit clockwise.
            const marks = Array.from({ length: 100 }, (_, i) => {
                const t = TOP + (i / 100) * TURN;
                return segment(toward(edge, t, i % 5 ? 0.79 : 0.73), toward(edge, t, 0.89));
            });
            const lit = on ? count : 0;
            return strokes(marks.slice(lit), ink, 1.2, faint) + strokes(marks.slice(0, lit), ink, 2.7, 1);
        }
        case 'rhythm': {
            const width = count > 8 ? 1.7 : count > 5 ? 2.3 : count > 4 ? 3.2 : count > 2 ? 3.6 : 6;
            return Array.from({ length: count }, (_, i) => {
                const scale = 0.6 + (0.3 * i) / Math.max(1, count - 1);
                const opacity = on ? 0.6 + (0.4 * i) / Math.max(1, count - 1) : 0.5;
                if (!art.pieces)
                    return strokes([outline(edge, scale)], ink, width, opacity);
                const step = 360 / art.pieces;
                const pieces = Array.from({ length: art.pieces }, (__, k) => {
                    const from = k * step + (i % 2 ? step / 2 : 0) + step * 0.09;
                    const points = [];
                    for (let a = 0; a <= 12; a += 1) {
                        points.push(toward(edge, TOP + ((from + (a / 12) * step * 0.82) / 360) * TURN, scale));
                    }
                    return `M${points.map(at).join('L')}`;
                });
                return strokes(pieces, ink, width, opacity, 'butt');
            }).join('');
        }
        case 'macros':
            return [0, 1, 2]
                .map((lobe) => {
                const lit = on && (art.all || lobe === 0);
                const middle = TOP + (lobe * TURN) / 3;
                if (count === 1) {
                    const [x, y] = polar(62, middle);
                    const eye = (r) => `cx="${n2(x)}" cy="${n2(y)}" r="${r}"`;
                    const o = lit ? 1 : faint;
                    return (`<circle ${eye(17)} fill="none" stroke="${ink}" stroke-width="1.6" stroke-opacity="${o}"/>` +
                        `<circle ${eye(12)} fill="none" stroke="${ink}" stroke-width="1.6" stroke-opacity="${o}"/>` +
                        `<circle ${eye(7)} fill="${ink}" fill-opacity="${o}"/>`);
                }
                const rays = [];
                for (let i = 0; i < count; i += 1) {
                    const t = middle + ((i - (count - 1) / 2) / count) * 1.72;
                    const end = toward(edge, t, 0.88);
                    if (far(end) >= 50)
                        rays.push(segment(polar(44, t), end));
                }
                return strokes(rays, ink, count <= 7 ? 4.6 : 1.6, lit ? 1 : faint * 0.8);
            })
                .join('');
        case 'goal':
            return strokes(Array.from({ length: 48 }, (_, i) => {
                const points = [];
                for (let r = 50; r <= 79; r += 3)
                    points.push(polar(r, (i / 48) * TURN + (r - 50) * 0.016));
                return `M${points.map(at).join('L')}`;
            }), ink, 1.2, on ? 0.8 : 0.5);
    }
}
function figureXml(parts, ink) {
    return parts
        .map((p) => p.kind === 'line'
        ? `<path d="${p.d}" fill="none" stroke="${ink}" stroke-width="${p.width}" stroke-linecap="round" stroke-linejoin="round"/>`
        : `<path d="${p.d}" fill="${p.kind === 'cut' ? HUB : ink}"/>`)
        .join('');
}
const HUB_RADIUS = {
    goal: 48,
    norm: 41,
    diary: 42,
    macros: 38,
    rhythm: 38,
};
function medalXml(id, options) {
    const art = (0, art_1.medalArt)(id);
    if (!art)
        return '';
    const { uid, size, earned: on, progress = 0, font } = options;
    const glow = on && !!options.glow;
    const [light, body, shade, dark] = METALS[on ? art.metal : 'locked'];
    const small = size <= 100;
    // In a row a locked one steps back, so the earned ones are seen at once.
    const lockedInk = small ? '#5C6268' : '#858B91';
    const lockedRim = small ? '#272A2E' : '#34383D';
    const edge = edgeOf(art);
    const face = outline(edge);
    const inner = outline(edge, 0.93);
    const metal = `url(#${uid}m)`;
    const ink = on ? `url(#${uid}i)` : lockedInk;
    const hub = (HUB_RADIUS[art.shape] ?? 43) + (small ? 17 : 15);
    const k = art.shape === 'macros' ? 0.6 : 0.68;
    const figure = art.figure === 'fox'
        ? `<g transform="translate(64 68) scale(1.6)">${foxMark_1.FOX_MARK.map((d) => `<path d="${d}" fill="${on ? light : lockedInk}"/>`).join('')}</g>`
        : `<g transform="translate(${n2(100 - 50 * k)} ${n2((small ? 95 : 96) - 50 * k)}) scale(${k})">${figureXml(figures_1.FIGURES[art.figure], ink)}</g>`;
    const letter = small ? 38 : 30;
    const plateW = Math.max(small ? 58 : 48, art.label.length * letter * 0.6 + (small ? 24 : 22));
    const plateH = small ? 50 : 40;
    const plateY = small ? 166 : 169;
    const plate = art.label
        ? `<rect x="${n2(100 - plateW / 2)}" y="${plateY - plateH / 2}" width="${n2(plateW)}" height="${plateH}" rx="${plateH / 2}" fill="${HUB}" stroke="${on ? metal : lockedRim}" stroke-width="3"/>` +
            `<text x="100" y="${n2(plateY + letter * 0.35)}" text-anchor="middle" font-family="${font}" font-weight="600" font-size="${letter}" fill="${on ? '#FFFFFF' : small ? '#767C82' : '#8B9197'}">${art.label}</text>`
        : '';
    const room = glow ? exports.GLOW_ROOM : 0;
    const full = (size * (200 + 2 * room)) / 200;
    return (`<svg xmlns="http://www.w3.org/2000/svg" width="${n2(full)}" height="${n2(full)}" viewBox="${-room} ${-room} ${200 + 2 * room} ${200 + 2 * room}"><defs>` +
        (glow
            ? `<radialGradient id="${uid}g" gradientUnits="userSpaceOnUse" cx="100" cy="100" r="${100 + room}" fx="100" fy="100"><stop offset="0.5" stop-color="${GLOWS[art.metal]}" stop-opacity="0.34"/><stop offset="0.75" stop-color="${GLOWS[art.metal]}" stop-opacity="0.1"/><stop offset="1" stop-color="${GLOWS[art.metal]}" stop-opacity="0"/></radialGradient>`
            : '') +
        `<linearGradient id="${uid}m" gradientUnits="userSpaceOnUse" x1="30" y1="15" x2="170" y2="185"><stop offset="0" stop-color="${light}"/><stop offset="0.38" stop-color="${body}"/><stop offset="0.62" stop-color="${shade}"/><stop offset="1" stop-color="${body}"/></linearGradient>` +
        `<linearGradient id="${uid}i" gradientUnits="userSpaceOnUse" x1="20" y1="0" x2="70" y2="105"><stop offset="0" stop-color="#FFFFFF"/><stop offset="0.45" stop-color="${light}"/><stop offset="1" stop-color="${body}"/></linearGradient>` +
        `<radialGradient id="${uid}f" gradientUnits="userSpaceOnUse" cx="70" cy="52" r="165" fx="70" fy="52"><stop offset="0" stop-color="${on && small ? body : shade}" stop-opacity="${on ? 0.75 : 0.35}"/><stop offset="0.6" stop-color="${on && small ? shade : dark}"/><stop offset="1" stop-color="#0B0C0D"/></radialGradient>` +
        `<radialGradient id="${uid}h" gradientUnits="userSpaceOnUse" cx="100" cy="100" r="${hub}" fx="100" fy="100"><stop offset="0" stop-color="${HUB}"/><stop offset="0.72" stop-color="${HUB}" stop-opacity="0.96"/><stop offset="1" stop-color="${HUB}" stop-opacity="0"/></radialGradient>` +
        `<clipPath id="${uid}c"><path d="${inner}"/></clipPath></defs>` +
        (glow ? `<circle cx="100" cy="100" r="${100 + room}" fill="url(#${uid}g)"/>` : '') +
        `<path d="${face}" fill="url(#${uid}f)"/>` +
        `<g clip-path="url(#${uid}c)"${!on && small ? ' opacity="0.45"' : ''}>${engraving(art, edge, metal, on)}</g>` +
        `<circle cx="100" cy="100" r="${hub}" fill="url(#${uid}h)"/>` +
        `<path d="${inner}" fill="none" stroke="${metal}" stroke-width="1" stroke-opacity="0.55"/>` +
        `<path d="${face}" fill="none" stroke="${on ? metal : lockedRim}" stroke-width="${on ? (small ? 6 : 4) : 3}" stroke-linejoin="round"/>` +
        (!on && progress > 0
            ? `<path d="${outline(edge, 1, progress)}" fill="none" stroke="${small ? '#6C7278' : '#E9ECEE'}" stroke-width="${small ? 4 : 4.5}" stroke-linecap="round" stroke-linejoin="round"/>`
            : '') +
        figure +
        plate +
        '</svg>');
}
}
};
const loaded = {};
function load(name) {
  if (!loaded[name]) modules[name]((loaded[name] = {}), load);
  return loaded[name];
}
return { medalXml: load('./draw').medalXml, medalArt: load('./art').medalArt };
})();
