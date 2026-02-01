import numpy as np
from collections import Counter
# без наследования от BaseEstimator в sklearn не работает cross_val_score
from sklearn.base import BaseEstimator


def find_best_split(feature_vector, target_vector):
    """
    Под критерием Джини здесь подразумевается следующая функция:
    $$Q(R) = -\frac {|R_l|}{|R|}H(R_l) -\frac {|R_r|}{|R|}H(R_r)$$,
    $R$ — множество объектов, $R_l$ и $R_r$ — объекты, попавшие в левое и правое поддерево,
     $H(R) = 1-p_1^2-p_0^2$, $p_1$, $p_0$ — доля объектов класса 1 и 0 соответственно.

    Указания:
    * Пороги, приводящие к попаданию в одно из поддеревьев пустого множества объектов, не рассматриваются.
    * В качестве порогов, нужно брать среднее двух сосдених (при сортировке) значений признака
    * Поведение функции в случае константного признака может быть любым.
    * При одинаковых приростах Джини нужно выбирать минимальный сплит.
    * За наличие в функции циклов балл будет снижен. Векторизуйте! :)

    :param feature_vector: вещественнозначный вектор значений признака
    :param target_vector: вектор классов объектов,  len(feature_vector) == len(target_vector)

    :return thresholds: отсортированный по возрастанию вектор со всеми возможными порогами, по которым объекты можно
     разделить на две различные подвыборки, или поддерева
    :return ginis: вектор со значениями критерия Джини для каждого из порогов в thresholds len(ginis) == len(thresholds)
    :return threshold_best: оптимальный порог (число)
    :return gini_best: оптимальное значение критерия Джини (число)
    """
    # ╰( ͡° ͜ʖ ͡° )つ──☆*:・ﾟ

    order = np.argsort(feature_vector)
    x_sorted = feature_vector[order]
    y_sorted = target_vector[order]

    # по условию берем среднее между соседними
    # и отбрасываем одинаковые
    not_eq = x_sorted[1:] != x_sorted[:-1]
    thresholds = (x_sorted[1:] + x_sorted[:-1]) / 2
    thresholds = thresholds[not_eq]
    
    # тут через кумулятивную сумму считаем колво единц 
    # дальшее ее удобно использовать для подсчета колва единиц в поддеревьях
    y_cumsum = np.cumsum(y_sorted)
    total = len(y_sorted)
    total_ones = y_cumsum[-1]

    # по условию берем только пороги,
    # которые разделяют на ненулевые поддервеья

    # здесь индексы возможных порогов
    idx = np.where(not_eq)[0]
    # тут колво объектов при каждом пороге
    R_l = idx + 1
    # колво объектов в правом поддереве
    R_r = total - R_l
    # колво единиц в левом и правом поддеревьях
    # на опредлеленном пороге
    ones_l = y_cumsum[idx]
    ones_r = total_ones - ones_l

    # ну а дальше формула
    p1_l = ones_l / R_l 
    p0_l = 1 - p1_l
    H_l = 1 - p1_l**2 - p0_l**2

    p1_r = ones_r / R_r
    p0_r = 1 - p1_r
    H_r = 1 - p1_r**2 - p0_r**2

    Q = -1 * (R_l / total)*H_l - (R_r / total)*H_r

    # обработка случая одинаковых макс значений
    # и выбор минимального порога по условию
    max_gini = np.max(Q)
    candidates = thresholds[Q == max_gini]
    threshold_best = np.min(candidates)
    gini_best = max_gini

    return thresholds, Q, threshold_best, gini_best


class DecisionTree(BaseEstimator):
    def __init__(self, feature_types, max_depth=None, min_samples_split=None, min_samples_leaf=None):
        if np.any(list(map(lambda x: x != "real" and x != "categorical", feature_types))):
            raise ValueError("There is unknown feature type")

        self._tree = {}
        self._feature_types = feature_types
        self._max_depth = max_depth
        self._min_samples_split = min_samples_split
        self._min_samples_leaf = min_samples_leaf

    def get_params(self, deep=True):
        return {'feature_types': self._feature_types, 
                'max_depth': self._max_depth, 
                'min_samples_split': self._min_samples_split,
                'min_samples_leaf': self._min_samples_leaf}
    
    def fit(self, X, y):
        self._fit_node(X, y, self._tree, depth=1)
        return self  # В sklearn fit всегда возвращает self

    def predict(self, X):
        return np.array([self._predict_node(x, self._tree) for x in X])


    def _fit_node(self, sub_X, sub_y, node, depth=1):
        # было sub_y != sub_y[0]
        # исправила на np.all(sub_y == sub_y[0])
        # чтобы правильно определять терминальные узлы
        # надо наоборт проверять, что все объекты одного класса
        if np.all(sub_y == sub_y[0]):
            node["type"] = "terminal"
            node["class"] = sub_y[0]
            return
        
        if (self._max_depth is not None and depth >= self._max_depth) or \
           (self._min_samples_split is not None and len(sub_y) < self._min_samples_split):
            node["type"] = "terminal"
            node["class"] = Counter(sub_y).most_common(1)
            return

        feature_best, threshold_best, gini_best, split = None, None, None, None
        # было range(1, )
        # поправила на начало с 0
        for feature in range(sub_X.shape[1]):
            feature_type = self._feature_types[feature]
            categories_map = {}

            if feature_type == "real":
                feature_vector = sub_X[:, feature]
            elif feature_type == "categorical":
                counts = Counter(sub_X[:, feature])
                clicks = Counter(sub_X[sub_y == 1, feature])
                ratio = {}

                # в цикле неправильно рассчитывался ratio
                # исправила на расчет доли y=1 в категории
                for key, value in counts.items():
                    if key in clicks:
                        current_click = clicks[key]
                    else:
                        current_click = 0
                    ratio[key] = current_click / value
                
                sorted_categories = sorted(ratio.keys(), key=lambda k: ratio[k]) 
                categories_map = dict(zip(sorted_categories, list(range(len(sorted_categories)))))
                # map выдает итератор, надо сделать список
                feature_vector = np.array([categories_map[x] for x in sub_X[:, feature]])
            else:
                raise ValueError
            
            if np.all(feature_vector == feature_vector[0]):
                continue

            # не поняла почему делаем не через min_samples_leaf
            # if len(feature_vector) == 3:
            #     continue

            _, _, threshold, gini = find_best_split(feature_vector, sub_y)
            if gini_best is None or gini > gini_best:
                feature_best = feature
                gini_best = gini
                split = feature_vector < threshold

                # не выбираем сплит, если одна из веток будет слишком маленькой
                n_left = split.sum()  # количество объектов в левом поддереве
                n_right = (~split).sum() 
                if self._min_samples_leaf is not None:
                    if n_left < self._min_samples_leaf or n_right < self._min_samples_leaf:
                        continue

                if feature_type == "real":
                    threshold_best = threshold
                elif feature_type == "categorical":
                    # threshold_best список категорий для левого поддерева
                    threshold_best = list(map(lambda x: x[0],
                                            filter(lambda x: x[1] < threshold, 
                                                   categories_map.items())))
                else:
                    raise ValueError

        if feature_best is None:
            node["type"] = "terminal"
            node["class"] = Counter(sub_y).most_common(1)
            return

        node["type"] = "nonterminal"

        node["feature_split"] = feature_best
        if self._feature_types[feature_best] == "real":
            node["threshold"] = threshold_best
        elif self._feature_types[feature_best] == "categorical":
            node["categories_split"] = threshold_best
        else:
            raise ValueError
        node["left_child"], node["right_child"] = {}, {}
        self._fit_node(sub_X[split], 
                       sub_y[split], node["left_child"], depth=depth+1)
        # тут добавила logical_not для сплитов
        self._fit_node(sub_X[np.logical_not(split)], 
                       sub_y[np.logical_not(split)], 
                       node["right_child"], depth=depth+1)


    def _predict_node(self, x, node):
        # ╰( ͡° ͜ʖ ͡° )つ──☆*:・ﾟ
        """
        1. Если текущий узел терминальный, то возвращаем класс, записанный в узле
        2. Иначе
        а) Определяем признак, по которому разделение в текущем узле (node["feature_split"])
        б) Если признак вещественный ("real"): идем в левое поддерево, 
                        если x[feature] < node["threshold"], иначе в правое
        в) Если признак категориальный ("categorical"): проверяем, принадлежит ли значение 
                            x[feature] списку категорий node["categories_split"] для левого поддерева
            Если да, идем в левое поддерево, иначе в правое
        3. Повторяем, пока не достигнем терминального узла.

        :param x: одномерный массив признаков для одного объекта
        :param node: словарь, описывающий текущий узел дерева (терминальный или нет)
        :return: предсказанный класс
        """
        if node["type"] == "terminal":
            return node["class"]

        feature = node["feature_split"]

        if self._feature_types[feature] == "real":
            if x[feature] < node["threshold"]:
                return self._predict_node(x, node["left_child"])
            else:
                return self._predict_node(x, node["right_child"])

        elif self._feature_types[feature] == "categorical":
            if x[feature] in node["categories_split"]:
                return self._predict_node(x, node["left_child"])
            else:
                return self._predict_node(x, node["right_child"])


    # def fit(self, X, y):
    #     self._fit_node(X, y, self._tree, depth=1)

    # def predict(self, X):
    #     predicted = []
    #     for x in X:
    #         predicted.append(self._predict_node(x, self._tree))
    #     return np.array(predicted)
